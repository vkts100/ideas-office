"""Drives your own logged-in ChatGPT in a real Chrome window to create an image.

First run: a Chrome window opens on chatgpt.com. Log in once; the login is kept in
local/browser-profile so later runs are automatic.
"""
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

PROFILE_DIR = Path(__file__).resolve().parent / "browser-profile"
CHATGPT_URL = "https://chatgpt.com/"
IMAGE_TIMEOUT_S = 420

# ChatGPT changes its page often, so try several ways to find the message box.
BOX_SELECTORS = [
    "#prompt-textarea",
    'div[contenteditable="true"][id*="prompt"]',
    'div.ProseMirror[contenteditable="true"]',
    'form div[contenteditable="true"]',
    'div[contenteditable="true"]',
    "form textarea",
    "textarea",
]
SEND_SELECTORS = [
    'button[data-testid="send-button"]',
    'button[aria-label*="Send"]',
    'button#composer-submit-button',
]


def _find_box(page):
    for sel in BOX_SELECTORS:
        loc = page.locator(sel)
        try:
            if loc.count() > 0 and loc.first.is_visible():
                return loc.first
        except Exception:
            pass
    return None


def _active_page(ctx):
    """Use the newest ChatGPT tab (login sometimes happens in another tab)."""
    pages = [p for p in ctx.pages if "chatgpt.com" in (p.url or "")]
    return pages[-1] if pages else (ctx.pages[-1] if ctx.pages else ctx.new_page())


def _wait_for_box(ctx, log, timeout_s=600):
    told = False
    end = time.time() + timeout_s
    while time.time() < end:
        page = _active_page(ctx)
        box = _find_box(page)
        if box:
            return page, box
        if not told:
            log("Please log in to ChatGPT in the opened Chrome window...")
            told = True
        time.sleep(1.5)
    raise RuntimeError("Could not find the ChatGPT message box (not logged in?)")


def _image_srcs(page):
    return page.evaluate(
        """() => Array.from(document.querySelectorAll('main img, [role="main"] img, img'))
              .filter(i => i.naturalWidth >= 400 && i.naturalHeight >= 400)
              .map(i => i.currentSrc || i.src)"""
    )


def _is_streaming(page):
    for sel in ['[data-testid="stop-button"]', 'button[aria-label*="Stop"]']:
        try:
            if page.locator(sel).count() > 0:
                return True
        except Exception:
            pass
    return False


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
        page.bring_to_front()
        page, box = _wait_for_box(ctx, log)

        # Fresh chat so old images are not picked up.
        page.goto(CHATGPT_URL, wait_until="domcontentloaded")
        page.bring_to_front()
        page, box = _wait_for_box(ctx, log, timeout_s=90)
        time.sleep(2)
        before = set(_image_srcs(page))

        if ref_images:
            log(f"Attaching {len(ref_images)} reference image(s)")
            page.locator('input[type="file"]').first.set_input_files([str(x) for x in ref_images])
            time.sleep(4 + 2 * len(ref_images))

        log("Typing prompt into ChatGPT")
        box.click()
        time.sleep(0.5)
        page.keyboard.insert_text("Create an image. " + prompt)
        time.sleep(1.5)

        sent = False
        for sel in SEND_SELECTORS:
            btn = page.locator(sel)
            try:
                if btn.count() > 0 and btn.first.is_enabled():
                    btn.first.click()
                    sent = True
                    break
            except Exception:
                pass
        if not sent:
            page.keyboard.press("Enter")

        log("Waiting for ChatGPT to finish the image...")
        deadline = time.time() + IMAGE_TIMEOUT_S
        src, stable_since = None, None
        while time.time() < deadline:
            new = [s for s in _image_srcs(page) if s not in before]
            if new:
                if new[-1] != src:
                    src, stable_since = new[-1], time.time()
                if not _is_streaming(page) and time.time() - stable_since > 8:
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
