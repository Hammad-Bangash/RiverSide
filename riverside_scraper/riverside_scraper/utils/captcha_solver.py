import os
import time
import base64
import logging
from typing import Optional
import requests
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)
if not logger.handlers:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

FCB_CREATE = "https://freecaptchabypass.com/createTask"
FCB_RESULT = "https://freecaptchabypass.com/getTaskResult"


class CaptchaSolveError(Exception):
    pass


def solve_captcha(
    captcha_url: str,
    client_key: Optional[str] = None,
    poll_interval: float = 2.0,
    timeout: float = 30.0,
    download_timeout: float = 15.0,
    requests_session: Optional[requests.Session] = None,
    save_dir: str = "captchas"
) -> str:
    """
    Downloads a CAPTCHA image from a URL, sends it to FreeCaptchaBypass,
    and returns the solved text. Saves the image locally for debugging.
    """

    if client_key is None:
        client_key = os.getenv("FCB_API_KEY", "").strip()
    if not client_key:
        raise CaptchaSolveError("API key not found in environment variables.")

    sess = requests_session or requests.Session()

    try:
        logger.info("Downloading CAPTCHA image from %s", captcha_url)
        resp = sess.get(captcha_url, timeout=download_timeout, verify=False)
        resp.raise_for_status()
        image_bytes = resp.content
    except Exception as e:
        raise CaptchaSolveError(f"Failed to download CAPTCHA image: {e}")

    # ✅ Save the image locally for verification
    os.makedirs(save_dir, exist_ok=True)
    file_path = os.path.join(save_dir, f"captcha_{int(time.time())}.png")
    try:
        with open(file_path, "wb") as f:
            f.write(image_bytes)
        logger.info("💾 Saved CAPTCHA image to %s", file_path)
    except Exception as e:
        logger.warning("⚠️ Failed to save CAPTCHA image: %s", e)

    try:
        b64 = base64.b64encode(image_bytes).decode("ascii")
    except Exception as e:
        raise CaptchaSolveError(f"Failed to base64-encode image: {e}")

    payload = {
        "clientKey": client_key,
        "task": {
            "type": "ImageToTextTask",
            "body": b64,
            "case": True,  # ✅ preserve case sensitivity
        },
    }

    try:
        logger.info("Creating task at FreeCaptchaBypass...")
        r = sess.post(FCB_CREATE, json=payload, timeout=15)
        r.raise_for_status()
        j = r.json()
    except Exception as e:
        raise CaptchaSolveError(f"Error calling FreeCaptchaBypass createTask: {e}")

    if j.get("errorId") and j["errorId"] != 0:
        raise CaptchaSolveError(f"FCB createTask error: {j}")

    task_id = j.get("taskId")
    if not task_id:
        raise CaptchaSolveError(f"FCB createTask returned no taskId: {j}")

    start = time.time()
    result_payload = {"clientKey": client_key, "taskId": task_id}

    while True:
        if time.time() - start > timeout:
            raise CaptchaSolveError("Timed out waiting for CAPTCHA solution")

        try:
            res = sess.post(FCB_RESULT, json=result_payload, timeout=15)
            res.raise_for_status()
            jr = res.json()
        except Exception as e:
            logger.warning("Error polling FCB getTaskResult (will retry): %s", e)
            time.sleep(poll_interval)
            continue

        if jr.get("errorId") and jr["errorId"] != 0:
            raise CaptchaSolveError(f"FCB getTaskResult error: {jr}")

        status = jr.get("status")
        if status == "processing":
            time.sleep(poll_interval)
            continue
        elif status == "ready":
            text = jr.get("solution", {}).get("text")
            if text is None:
                raise CaptchaSolveError(f"FCB returned ready but no text: {jr}")
            logger.info("✅ CAPTCHA solved: %s", text.strip())
            return text.strip()

        logger.warning("Unexpected FCB status: %s — response: %s", status, jr)
        time.sleep(poll_interval)
