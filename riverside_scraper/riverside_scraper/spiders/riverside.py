import scrapy
import json
import os
import re
from urllib.parse import urljoin
from dotenv import load_dotenv
from riverside_scraper.utils.captcha_solver import solve_captcha, CaptchaSolveError

load_dotenv()

class RiversideLoginSpider(scrapy.Spider):
    name = "riverside_login"
    start_urls = ["https://epublic-access.riverside.courts.ca.gov/public-portal/?q=user/login"]
    custom_settings = {"LOG_LEVEL": "INFO"}

    def save_html(self, response, name):
        filename = f"{name}.html"
        with open(filename, "wb") as f:
            f.write(response.body)
        self.logger.info(f"💾 Saved {filename}")

    def parse(self, response):
        captcha_img = response.css("img[title='Image CAPTCHA']::attr(src)").get()
        solved_text = ""
        if captcha_img:
            captcha_url = urljoin(response.url, captcha_img)
            self.logger.info(f"Captcha URL: {captcha_url}")
            solved_text = solve_captcha(captcha_url)
            self.logger.info(f"Solved CAPTCHA: {solved_text}")
        else:
            self.logger.warning("CAPTCHA not found on page.")

        formdata = {
            "name": os.getenv("RIVERSIDE_USERNAME", ""),
            "pass": os.getenv("RIVERSIDE_PASSWORD", ""),
            "form_id": "user_login",
            "captcha_response": solved_text,
        }
        self.logger.info("Submitting login form...")
        yield scrapy.FormRequest.from_response(
            response,
            formdata=formdata,
            callback=self.after_login,
        )
    def after_login(self, response):

        if "Logout" in response.text or "Case Search" in response.text:
            self.logger.info("Login successful — navigating to Case Search.")
            yield scrapy.Request(
                "https://epublic-access.riverside.courts.ca.gov/public-portal/?q=node/379",
                callback=self.goto_case_search,
                dont_filter=True
            )
        else:
            self.logger.error("Login failed — check credentials or CAPTCHA.")
            self.save_html(response, "login_failed")

    def goto_case_search(self, response):
        self.save_html(response, "case_search_page")

        case_number = os.getenv("RIVERSIDE_CASE_NUMBER", "").strip()

        math_question = response.xpath(
            "//div[contains(@class, 'form-item-captcha-response')]//text()[contains(., '=')]"
        ).get()

        captcha_answer = ""
        if math_question:
            match = re.search(r"(\d+)\s*([+\-*x])\s*(\d+)", math_question)
            if match:
                a, op, b = match.groups()
                a, b = int(a), int(b)
                captcha_answer = str(a + b if op == "+" else a - b if op == "-" else a * b)
                self.logger.info(f"Solved CAPTCHA: {a} {op} {b} = {captcha_answer}")
            else:
                self.logger.warning(f"Could not parse math question: {math_question}")
                return
        else:
            self.logger.warning("No CAPTCHA question found.")
            return

        formdata = {
            "data(147057)": case_number,
            "captcha_response": captcha_answer,
            "op": "Search", 
        }

        yield scrapy.FormRequest.from_response(
            response,
            formid="ecp-searchform-form",
            formdata=formdata,
            clickdata={"id": "edit-submit"},
            callback=self.parse_case_details,
        )

    

    def parse_case_details(self, response):

        # Locate the case result table row
        case_link = response.xpath(
            "//table[contains(@class, 'searchResultsPage')]//tr[td//a]/td[3]//a/@href"
        ).get()

        if not case_link:
            self.logger.warning("No case link found in the search results.")
            return

        full_case_url = response.urljoin(case_link)

        yield scrapy.Request(
            full_case_url,
            callback=self.parse_case_info,
            dont_filter=True
        )
    def parse_case_info(self, response):
        self.save_html(response, "case_info")

        def clean(text):
            return re.sub(r'\s+', ' ', text.strip()).title() if text else ''

        case_number = response.xpath(
            'normalize-space(//td[@style="color: #CC0000; font-size:18px;"]/b/text())'
        ).get()
        filed_date = response.xpath(
            'normalize-space(//td[contains(text(), "Filed Date")]/following-sibling::td/text())'
        ).get()
        case_type = response.xpath(
            'normalize-space(//td[contains(@style, "text-align: center; overflow-wrap: normal;")]/b/text())'
        ).get()
        status = response.xpath(
            'normalize-space(//td[contains(text(), "Case Status")]/following-sibling::td/text())'
        ).get()
        description = response.xpath(
            'normalize-space(//td[contains(@style, "text-align: center; font-size:18px;")]/text())'
        ).get()

        party_rows = response.xpath('(//table[contains(@id, "tree_table")])[1]/tbody/tr')
        party_list = []
        for row in party_rows:
            name = row.xpath('.//td[2]//text()').getall()
            role = row.xpath('.//td[3]//text()').getall()
            represented_by = row.xpath('.//td[4]//text()').getall() or []

            name = clean(" ".join(name))
            role = clean(" ".join(role))
            represented_by = clean(" ".join(represented_by))

            if name and role and "judge" not in role.lower():
                party_list.append({
                    "name": name,
                    "type": role,
                    "represented_by": represented_by
                })

        data = {
            "Case Number": (case_number or "").strip(),
            "Filed Date": self.format_date(filed_date),
            "Case Type": clean(case_type or ""),
            "Status": clean(status or ""),
            "Description": clean(description or ""),
        }

        for i, party in enumerate(party_list, start=1):
            data[f"Party{i} Name"] = party["name"]
            data[f"Party{i} Type"] = party["type"]

        self.logger.info(f"Extracted Case Info: {data}")
        
        yield data

    def format_date(self, date_str):
        if not date_str:
            return ""
        try:
            from datetime import datetime
            dt = datetime.strptime(date_str.strip(), "%m/%d/%Y")
            return dt.strftime("%Y-%m-%d")
        except Exception:
            return date_str.strip()