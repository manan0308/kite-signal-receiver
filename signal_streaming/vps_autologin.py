from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import time
from pathlib import Path

from kiteconnect import KiteConnect
from pyotp import TOTP
from selenium import webdriver
from selenium.common.exceptions import StaleElementReferenceException
from selenium.webdriver.common.by import By
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.support.ui import WebDriverWait


def read_credentials(path: str | Path) -> tuple[str, str, str, str, str]:
    parts = Path(path).read_text(encoding="utf-8").split()
    if len(parts) < 5:
        raise RuntimeError(
            f"{path} must contain: KITE_API_KEY KITE_API_SECRET USER_ID PASSWORD TOTP_SECRET"
        )
    return parts[0], parts[1], parts[2], parts[3], parts[4]


def build_driver(headless: bool = True) -> webdriver.Chrome:
    options = webdriver.ChromeOptions()
    chrome_binary = os.environ.get("CHROME_BINARY")
    if chrome_binary:
        options.binary_location = chrome_binary

    if headless:
        options.add_argument("--headless=new")
    options.add_argument("--no-sandbox")
    options.add_argument("--disable-dev-shm-usage")
    options.add_argument("--disable-gpu")
    options.add_argument("--disable-extensions")
    options.add_argument("--window-size=1920,1080")

    return webdriver.Chrome(options=options)


def safe_send_keys(wait: WebDriverWait, locator: tuple[str, str], text: str, retries: int = 3) -> None:
    for attempt in range(retries):
        try:
            element = wait.until(EC.element_to_be_clickable(locator))
            element.clear()
            element.send_keys(text)
            return
        except StaleElementReferenceException:
            if attempt == retries - 1:
                raise
            time.sleep(0.5)


def safe_click(wait: WebDriverWait, locator: tuple[str, str], retries: int = 3) -> None:
    for attempt in range(retries):
        try:
            wait.until(EC.element_to_be_clickable(locator)).click()
            return
        except StaleElementReferenceException:
            if attempt == retries - 1:
                raise
            time.sleep(0.5)


def _autologin_unlocked(api_key_file: str | Path, access_token_file: str | Path, headless: bool = True) -> str:
    api_key, api_secret, user_id, password, totp_secret = read_credentials(api_key_file)
    kite = KiteConnect(api_key=api_key)
    driver = build_driver(headless=headless)
    request_token = None

    try:
        driver.get(kite.login_url())
        wait = WebDriverWait(driver, 30)

        safe_send_keys(
            wait,
            (By.XPATH, '//input[@id="userid" or @name="user_id" or contains(@placeholder,"User")]'),
            user_id,
        )
        safe_send_keys(wait, (By.XPATH, '//input[@type="password"]'), password)
        safe_click(wait, (By.XPATH, '//button[@type="submit"]'))
        time.sleep(1.5)

        safe_send_keys(
            wait,
            (By.XPATH, '//input[@type="number" or @inputmode="numeric" or contains(@placeholder,"PIN")]'),
            TOTP(totp_secret).now(),
        )

        authorization_clicked = False
        for _ in range(80):
            current_url = driver.current_url
            if "request_token=" in current_url:
                request_token = current_url.split("request_token=", 1)[1].split("&", 1)[0]
                break
            if not authorization_clicked:
                authorize_buttons = driver.find_elements(
                    By.XPATH,
                    '//button[@type="submit" and normalize-space()="Authorize"]',
                )
                if authorize_buttons:
                    authorize_buttons[0].click()
                    authorization_clicked = True
            time.sleep(0.5)

        if not request_token:
            for handle in driver.window_handles:
                driver.switch_to.window(handle)
                current_url = driver.current_url
                if "request_token=" in current_url:
                    request_token = current_url.split("request_token=", 1)[1].split("&", 1)[0]
                    break

        if not request_token:
            raise RuntimeError(
                f"Could not find request_token. Final page title: {driver.title}"
            )
    finally:
        driver.quit()

    session = kite.generate_session(request_token, api_secret=api_secret)
    access_token = session.get("access_token")
    if not access_token:
        raise RuntimeError(f"Kite did not return access_token: {json.dumps(session)}")

    access_token_path = Path(access_token_file)
    access_token_path.write_text(access_token, encoding="utf-8")
    access_token_path.chmod(0o600)
    return access_token


def autologin(api_key_file: str | Path, access_token_file: str | Path, headless: bool = True) -> str:
    access_token_path = Path(access_token_file).resolve()
    lock_path = access_token_path.with_name(".kite_auth.lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with lock_path.open("a+", encoding="utf-8") as lock_handle:
        lock_path.chmod(0o600)
        fcntl.flock(lock_handle, fcntl.LOCK_EX)
        return _autologin_unlocked(
            api_key_file,
            access_token_file,
            headless=headless,
        )


def main() -> None:
    parser = argparse.ArgumentParser(description="Headless Kite autologin for the VPS receiver.")
    parser.add_argument("--api-key-file", default="api_key.txt")
    parser.add_argument("--access-token-file", default="access_token.txt")
    parser.add_argument("--visible", action="store_true", help="Run Chrome visibly for debugging.")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s | %(levelname)s | %(message)s")
    autologin(args.api_key_file, args.access_token_file, headless=not args.visible)
    print(f"Wrote {args.access_token_file}")


if __name__ == "__main__":
    main()
