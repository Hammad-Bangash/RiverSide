from utils.captcha_solver import solve_captcha

captcha_text = solve_captcha("https://epublic-access.riverside.courts.ca.gov/public-portal/?q=image_captcha&sid=62455021&ts=1761738711")
print("✅ Solved CAPTCHA:", captcha_text)