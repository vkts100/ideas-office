"""Drives your own logged-in ChatGPT in a real Chrome window to create an image.

First run: a Chrome window opens on chatgpt.com. Log in once; the login is kept in
local/browser-profile so later runs are automatic.
"""
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

PROFILE_DIR = Path(__file__).resolve().parent / "browser-profile"
CHATGPT_URL = "https://chatgpt.com/"
IMAGE_TIMEOUT_S = 360


def _wait_for_login(page, log):
    for _ in range(600):  # up to 10 minutes for the first manual login
        if page.locator("#prompt-textarea").count() > 0:
            return
        if _ == 0:
            log("Please log in to ChatGPT in the opened Chrome window...")
        time.sleep(1)
    raise RuntimeError("ChatGPT login not detected")


def _image_srcs(page):
    return page.evaluate(
        """() => Array.from(document.querySelectorAll('main img'))
              .filter(i => i.naturalWidth >= 512 && i.naturalHeight >= 512)
              .map(i => i.currentSrc || i.src)"""
    )


def create_image(prompt: str, ref_images: list, out_path: Path, log=print) -> Path:
    PROFILE_DIR.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        try:
            ctx = p.chromium.launch_persistent_context(
                str(PROFILE_DIR), channel="chrome", headless=False, accept_downloads=True,
                args=["--disable-blink-features=AutomationControlled"],
            )
        except Exception:
            ctx = p.chromium.launch_persistent_context(str(PROFILE_DIR), headless=False, accept_downloads=True)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(CHATGPT_URL, wait_until="domcontentloaded")
        _wait_for_login(page, log)

        # Start a fresh chat so old images are not picked up.
        page.goto(CHATGPT_URL, wait_until="domcontentloaded")
        page.wait_for_selector("#prompt-textarea", timeout=60000)
        before = set(_image_srcs(page))

        if ref_images:
            log(f"Attaching {len(ref_images)} reference image(s)")
            page.locator('input[type="file"]').first.set_input_files([str(x) for x in ref_images])
            time.sleep(4 + 2 * len(ref_images))

        log("Sending prompt to ChatGPT")
        box = page.locator("#prompt-textarea")
        box.click()
        page.keyboard.insert_text("Create an image. " + prompt)
        time.sleep(1)
        page.keyboard.press("Enter")

        log("Waiting for ChatGPT to finish the image...")
        deadline = time.time() + IMAGE_TIMEOUT_S
        src, stable_since = None, None
        while time.time() < deadline:
            new = [s for s in _image_srcs(page) if s not in before]
            if new:
                if new[-1] != src:
                    src, stable_since = new[-1], time.time()
                streaming = page.locator('[data-testid="stop-button"]').count() > 0
                if not streaming and time.time() - stable_since > 8:
                    break
            time.sleep(2)
        if not src:
            ctx.close()
            raise RuntimeError("ChatGPT did not return an image in time")

        log("Downloading image")
        resp = ctx.request.get(src)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_bytes(resp.body())
        ctx.close()
        return out_path
