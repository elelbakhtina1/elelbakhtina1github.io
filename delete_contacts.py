import os
import time
from pathlib import Path
from typing import Callable, Optional

from playwright.sync_api import Page, sync_playwright

MAX_DELETIONS = 500
PAUSE = 1.5
HEADLESS = False
SESSION_DIR = str(Path.home() / "max_tool_session")

CONTACTS_BUTTON = (
    "#app > div.container.svelte-12qhfyh > div.app.app--mainActive.svelte-1aijhs3 > nav > "
    "div > div.bottomGroup.svelte-174ybgs > button:nth-child(1) > span.icon.svelte-xwrwgf > "
    "div > div > canvas"
)
CONTACTS_BUTTON_FALLBACK = (
    "nav button:has-text('Контакты'), "
    "nav button:has-text('Contacts'), "
    "button[aria-label='Контакты'], "
    "button[aria-label='Contacts']"
)
CONTACT_ITEM = "main div.item.svelte-rg2upy, main div[role='presentation'].item"
THREE_DOTS_BUTTON = "button:has(svg > use), button[aria-label='Ещё'], button[aria-label='More']"
DELETE_MENU_ITEM = "text=Удалить"


def make_logger(progress_callback: Optional[Callable[[str], None]] = None):
    def _log(message: str):
        print(message, flush=True)
        if progress_callback:
            progress_callback(message)

    return _log


def stop_requested(stop_flag=None) -> bool:
    if stop_flag is None:
        return False
    if callable(stop_flag):
        return bool(stop_flag())
    if hasattr(stop_flag, "is_set"):
        return bool(stop_flag.is_set())
    return bool(stop_flag)


def open_contacts(page: Page, log) -> bool:
    try:
        if "web.max.ru" not in page.url:
            page.goto("https://web.max.ru/", wait_until="domcontentloaded")
    except Exception:
        page.goto("https://web.max.ru/", wait_until="domcontentloaded")

    try:
        page.wait_for_selector("nav, aside, main", timeout=30000)
    except Exception:
        log("⚠️ Max не загрузился: не вижу навигацию")

    for selector in [CONTACTS_BUTTON, CONTACTS_BUTTON_FALLBACK]:
        try:
            button = page.locator(selector)
            if button.count() > 0 and button.first.is_visible():
                button.first.click()
                log("📁 Раздел «Контакты» открыт автоматически")
                time.sleep(2)
                return True
        except Exception:
            continue

    try:
        page.keyboard.press("Escape")
        page.mouse.click(72, 736)
        time.sleep(2)
        if page.locator(CONTACT_ITEM).count() > 0:
            log("📁 Раздел «Контакты» открыт через запасной клик")
            return True
    except Exception:
        pass

    log("❌ Кнопка «Контакты» не найдена")
    return False


def run(
    page: Page,
    max_deletions: int = MAX_DELETIONS,
    progress_callback: Optional[Callable[[str], None]] = None,
    stop_flag=None,
):
    log = make_logger(progress_callback)
    if not open_contacts(page, log):
        return 0

    deleted = 0
    skipped_streak = 0
    while deleted < max_deletions and not stop_requested(stop_flag):
        items = page.locator(CONTACT_ITEM)
        if items.count() == 0:
            log("🔍 Контактов больше нет.")
            break

        first_contact = None
        for index in range(min(items.count(), 20)):
            candidate = items.nth(index)
            try:
                if candidate.is_visible():
                    first_contact = candidate
                    break
            except Exception:
                continue

        if first_contact is None:
            log("🔍 Видимых контактов нет.")
            break

        name_element = first_contact.locator("span.text.svelte-1riu5uh, span.text").first
        try:
            name = name_element.inner_text().strip() if name_element.count() else first_contact.inner_text().split("\n")[0]
        except Exception:
            name = "неизвестный"

        three_dots = first_contact.locator(THREE_DOTS_BUTTON)
        if not three_dots.count():
            skipped_streak += 1
            log(f"❓ {name}: кнопка «три точки» не найдена. Пропускаю.")
            page.keyboard.press("Escape")
            time.sleep(1)
            if skipped_streak >= 10:
                log("⚠️ 10 контактов подряд без меню, останавливаю удаление")
                break
            continue

        skipped_streak = 0
        try:
            three_dots.first.click()
        except Exception:
            three_dots.first.click(force=True)

        try:
            page.wait_for_selector(DELETE_MENU_ITEM, timeout=3000)
            log(f"👁️ Меню открыто для {name}")
            time.sleep(0.5)
        except Exception:
            log(f"❓ {name}: меню с «Удалить» не появилось. Закрываю и пропускаю.")
            page.keyboard.press("Escape")
            time.sleep(1)
            continue

        delete_item = page.locator(DELETE_MENU_ITEM)
        if delete_item.count():
            delete_item.first.click()
            time.sleep(0.5)
            confirm_button = page.locator("button:has-text('Да'), button:has-text('Удалить'), button:has-text('Delete')")
            if confirm_button.count() and confirm_button.first.is_visible():
                confirm_button.first.click()
            deleted += 1
            log(f"🗑️ {name} — удалён ({deleted}/{max_deletions})")
            time.sleep(PAUSE)
        else:
            log(f"❓ {name}: пункт «Удалить» исчез. Пропускаю.")
            page.keyboard.press("Escape")
            time.sleep(1)

    log(f"🏁 Завершено. Удалено контактов: {deleted}")
    return deleted


def main():
    os.makedirs(SESSION_DIR, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch_persistent_context(
            user_data_dir=SESSION_DIR,
            headless=HEADLESS,
            locale="ru-RU",
            viewport={"width": 1280, "height": 800},
        )
        page = browser.pages[0] if browser.pages else browser.new_page()
        page.goto("https://web.max.ru/", wait_until="domcontentloaded")
        try:
            run(page)
        finally:
            browser.close()


if __name__ == "__main__":
    main()
