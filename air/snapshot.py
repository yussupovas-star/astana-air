"""Скриншот дашборда для Telegram через headless Chrome.

На раннерах GitHub (ubuntu-latest) Chrome предустановлен. Если браузера нет или он
упал — возвращаем None, и сводка уходит обычным текстом.
"""
import os
import shutil
import subprocess

CANDIDATES = [
    os.environ.get("CHROME_BIN", ""),
    "google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
]

WIDTH = 500     # headless Chrome не даёт окно уже ~500 px
HEIGHT = 1250   # верх страницы: светофор, советы, смог, прогноз, график


def find_chrome():
    for c in CANDIDATES:
        if not c:
            continue
        path = c if os.path.isabs(c) else shutil.which(c)
        if path and os.path.exists(path):
            return path
    return None


def capture(html_path, out_path, width=WIDTH, height=HEIGHT, timeout=60):
    chrome = find_chrome()
    if not chrome:
        print("Скриншот: Chrome не найден — отправим только текст.")
        return None
    if os.path.exists(out_path):
        os.remove(out_path)
    cmd = [
        chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--hide-scrollbars",
        "--force-device-scale-factor=2", "--window-size=%d,%d" % (width, height),
        "--virtual-time-budget=3000", "--screenshot=%s" % os.path.abspath(out_path),
        "file://" + os.path.abspath(html_path),
    ]
    try:
        subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                       timeout=timeout, check=False)
    except Exception as e:
        print("Скриншот: не получилось (%s)" % type(e).__name__)
        return None
    if os.path.exists(out_path) and os.path.getsize(out_path) > 5000:
        return out_path
    print("Скриншот: Chrome не создал файл — отправим только текст.")
    return None
