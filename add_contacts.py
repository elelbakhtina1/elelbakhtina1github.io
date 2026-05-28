import json
import os
import random
import re
import time
import traceback
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote

from playwright.sync_api import Page, sync_playwright

MY_CHAT_NAME = "Объявления НОВОСИБИРСК НСО"
TARGET_CHAT_ID = "72206662763247"

BASE_DIR = Path(__file__).resolve().parent
SESSION_DIR = str(Path.home() / "max_tool_session")
PROGRESS_FILE = str(BASE_DIR / "add_contacts_progress.json")

PAUSE_AFTER_ADD = (0.25, 0.55)
PAUSE_BEFORE_CLICK = (1.0, 1.2)
LIST_SETTLE_TIMEOUT = 3.0
END_OF_LIST_RETRIES = 2

LETTERS = "АБВГДЕЁЖЗИЙКЛМНОПРСТУФХЦЧШЩЭЮЯ" + "ABCDEFGHIJKLMNOPQRSTUVWXYZ"

SEARCH_INPUT = (
    "#app > div.container.svelte-12qhfyh"
    " > div.app.app--mainActive.svelte-1aijhs3"
    " > main > div > div.layout.svelte-zkp0ld.absolute"
    " > div.cropped.svelte-18b7i7k > div.scrollable.svelte-18b7i7k"
    " > div > div > div > div.wrapper.svelte-13fay8c"
    " > div.sticky.svelte-13fay8c > div > div.search.svelte-iorjlc > div > input"
)
BACK_BTN = (
    "#app > div.container.svelte-12qhfyh"
    " > div.app.app--mainActive.svelte-1aijhs3"
    " > main > div > div.layout.svelte-zkp0ld.absolute"
    " > div.header.svelte-eczba2 > div > button"
)
OPEN_PANEL_BTN = (
    "#app > div.container.svelte-12qhfyh"
    " > div.app.app--mainActive.svelte-1aijhs3"
    " > main > div > div > div.topbar.svelte-1rr87da"
    " > div > div > div > button.main.svelte-1hrr6vf.content--clickable"
)
MEMBERS_TAB_BTN = (
    "#app > div.container.svelte-12qhfyh"
    " > div.app.app--mainActive.svelte-1aijhs3"
    " > main > div > div.layout.svelte-zkp0ld.absolute"
    " > div.cropped.svelte-18b7i7k > div.scrollable.svelte-18b7i7k"
    " > div > div > div > div.wrapper.svelte-13fay8c"
    " > div.sticky.svelte-13fay8c > div > div.tabs.svelte-iorjlc"
    " > div > ul > li:nth-child(1) > button"
)
MEMBERS_TAB_ACTIVE = (
    "#app > div.container.svelte-12qhfyh"
    " > div.app.app--mainActive.svelte-1aijhs3"
    " > main > div > div.layout.svelte-zkp0ld.absolute"
    " > div.cropped.svelte-18b7i7k > div.scrollable.svelte-18b7i7k"
    " > div > div > div > div.wrapper.svelte-13fay8c"
    " > div.sticky.svelte-13fay8c > div > div.tabs.svelte-iorjlc"
    " > div > ul > li.item.svelte-rzdq03.active-item"
)
MAIN_PANEL = (
    "#app > div.container.svelte-12qhfyh"
    " > div.app.app--mainActive.svelte-1aijhs3 > main"
)
MEMBER_ROW = f"{MAIN_PANEL} div[role='presentation'].item button.cell--clickable"
ADD_CONTACT_BTN = (
    "#app > div.container.svelte-12qhfyh"
    " > div.app.app--mainActive.svelte-1aijhs3"
    " > main > div > div.layout.svelte-zkp0ld.absolute"
    " > div.cropped.svelte-18b7i7k > div.scrollable.svelte-18b7i7k"
    " > div > div > div > div.actions.svelte-1jqumeq"
    " > div:nth-child(2)"
    " > button.button.button--large.button--neutral-primary.button--stretched.svelte-1mh65dw"
    " > span.button-inner.svelte-1mh65dw > span > span"
)
SAVE_BTN = (
    "#app > div.container.svelte-12qhfyh"
    " > div.app.app--mainActive.svelte-1aijhs3"
    " > main > div > div.layout.svelte-zkp0ld.absolute"
    " > div.buttons.svelte-1efleet"
    " > button.button.button--large.button--neutral-primary.button--stretched.svelte-1mh65dw"
    " > span.button-inner.svelte-1mh65dw > span > span"
)
SKIP_TEXTS = {
    "добавить участников",
    "пригласить по ссылке",
    "add members",
    "invite via link",
    "invite link",
}


def target_url(target_chat_id: str = TARGET_CHAT_ID) -> str:
    cid = str(target_chat_id).strip()
    if cid.startswith("http://") or cid.startswith("https://"):
        return cid
    return f"https://web.max.ru/im/chat/{quote(cid, safe='-')}"


def human_pause(min_seconds: float, max_seconds: Optional[float] = None):
    if max_seconds is None:
        max_seconds = min_seconds * 1.25
    time.sleep(random.uniform(min_seconds, max_seconds))


def stop_requested(stop_flag=None) -> bool:
    if stop_flag is None:
        return False
    if callable(stop_flag):
        return bool(stop_flag())
    if hasattr(stop_flag, "is_set"):
        return bool(stop_flag.is_set())
    return bool(stop_flag)


def make_logger(progress_callback: Optional[Callable[[str], None]] = None):
    def _log(message: str):
        print(message, flush=True)
        if progress_callback:
            progress_callback(message)

    return _log


def progress_file_for_chat(target_chat_id: str) -> Path:
    safe_id = re.sub(r"[^0-9A-Za-z_-]+", "_", str(target_chat_id).strip()) or "default"
    return BASE_DIR / f"add_contacts_progress_{safe_id}.json"


def load_progress(target_chat_id: str = TARGET_CHAT_ID) -> set[str]:
    paths = [progress_file_for_chat(target_chat_id), Path(PROGRESS_FILE)]
    for path in paths:
        try:
            if path.exists():
                with open(path, "r", encoding="utf-8") as file:
                    return set(json.load(file))
        except Exception:
            continue
    return set()


def save_progress(done: set[str], target_chat_id: str = TARGET_CHAT_ID):
    with open(progress_file_for_chat(target_chat_id), "w", encoding="utf-8") as file:
        json.dump(sorted(done), file, ensure_ascii=False, indent=2)


def in_target_chat(page: Page, target_chat_id: str) -> bool:
    return str(target_chat_id).strip() in page.url and "/im/chat/" in page.url


def in_member_profile(page: Page) -> bool:
    url = page.url
    return (
        bool(re.search(r"web\.max\.ru/\d+$", url))
        or bool(re.search(r"web\.max\.ru/\d+[/?#]", url))
    ) and "im/chat" not in url


def go_to_target_chat(page: Page, target_chat_id: str, log):
    if in_target_chat(page, target_chat_id):
        return
    log("   🔁 Возвращаюсь в чужой чат...")
    page.goto(target_url(target_chat_id), wait_until="domcontentloaded")
    human_pause(1.1, 1.8)
    try:
        page.wait_for_selector("main", timeout=20000)
    except Exception:
        pass


def get_search_input(page: Page):
    for selector in [
        SEARCH_INPUT,
        f"{MAIN_PANEL} input[placeholder*='Поиск']",
        f"{MAIN_PANEL} input[placeholder*='Search']",
        f"{MAIN_PANEL} input",
    ]:
        try:
            inputs = page.locator(selector)
            count = min(inputs.count(), 8)
            for index in range(count):
                element = inputs.nth(index)
                if element.is_visible():
                    return element
        except Exception:
            continue
    return None


def panel_is_open(page: Page) -> bool:
    return get_search_input(page) is not None


def members_tab_is_active(page: Page) -> bool:
    try:
        if page.locator(MEMBERS_TAB_ACTIVE).count() > 0:
            return True
    except Exception:
        pass
    try:
        active_text = page.locator(f"{MAIN_PANEL} li[class*='active']").first.inner_text().lower()
        return "участ" in active_text or "member" in active_text
    except Exception:
        return False


def ensure_members_tab(page: Page) -> bool:
    if members_tab_is_active(page):
        return True
    selectors = [
        MEMBERS_TAB_BTN,
        f"{MAIN_PANEL} button:has-text('Участники')",
        f"{MAIN_PANEL} button:has-text('Members')",
    ]
    for selector in selectors:
        try:
            button = page.locator(selector)
            if button.count() > 0 and button.first.is_visible():
                button.first.click()
                human_pause(0.55, 0.9)
                return True
        except Exception:
            continue
    return members_tab_is_active(page)


def open_panel(page: Page) -> bool:
    if panel_is_open(page):
        ensure_members_tab(page)
        return True
    for selector in [
        OPEN_PANEL_BTN,
        f"{MAIN_PANEL} button.main.svelte-1hrr6vf.content--clickable",
        f"{MAIN_PANEL} header button",
    ]:
        try:
            element = page.locator(selector)
            if element.count() > 0 and element.first.is_visible():
                element.first.click()
                human_pause(1.1, 1.7)
                if panel_is_open(page):
                    ensure_members_tab(page)
                    return True
        except Exception:
            continue
    try:
        page.mouse.click(720, 60)
        human_pause(1.0, 1.5)
        if panel_is_open(page):
            ensure_members_tab(page)
            return True
    except Exception:
        pass
    return False


def type_search(page: Page, text: str) -> bool:
    input_element = get_search_input(page)
    if input_element is None:
        return False
    try:
        input_element.click()
        human_pause(0.08, 0.22)
        page.keyboard.press("Control+A")
        page.keyboard.press("Backspace")
        human_pause(0.08, 0.2)
        if text:
            input_element.type(text, delay=random.randint(35, 70))
        human_pause(1.2, 2.1)
        return True
    except Exception:
        return False


def press_back(page: Page) -> bool:
    for selector in [BACK_BTN, "button[aria-label='Назад']", "button[aria-label='Back']"]:
        try:
            button = page.locator(selector)
            if button.count() > 0 and button.first.is_visible():
                button.first.click()
                human_pause(0.35, 0.75)
                return True
        except Exception:
            continue
    try:
        page.keyboard.press("Alt+Left")
        human_pause(0.35, 0.75)
        return True
    except Exception:
        return False


def restore_state(page: Page, target_chat_id: str, letter: str, log):
    go_to_target_chat(page, target_chat_id, log)
    if not open_panel(page):
        log("   ⚠️ Панель чата не открылась")
        return False
    ensure_members_tab(page)
    return type_search(page, letter)


def member_scroller_script(action: str) -> str:
    return f"""
        () => {{
            const main = document.querySelector('main');
            if (!main) return false;
            const rows = Array.from(main.querySelectorAll("div[role='presentation'].item button.cell--clickable"));
            let scroller = null;
            for (const row of rows) {{
                let node = row.parentElement;
                while (node && node !== main) {{
                    const style = window.getComputedStyle(node);
                    if ((style.overflowY === 'auto' || style.overflowY === 'scroll') && node.scrollHeight > node.clientHeight + 8) {{
                        scroller = node;
                        break;
                    }}
                    node = node.parentElement;
                }}
                if (scroller) break;
            }}
            if (!scroller) {{
                const search = main.querySelector("input[placeholder*='Поиск'], input[placeholder*='Search']");
                if (search) {{
                    let node = search.parentElement;
                    while (node && node !== main) {{
                        const candidates = Array.from(node.querySelectorAll('.scrollable, [class*="scrollable"]'));
                        scroller = candidates.find(el => el.scrollHeight > el.clientHeight + 8);
                        if (scroller) break;
                        node = node.parentElement;
                    }}
                }}
            }}
            if (!scroller) return false;
            const before = scroller.scrollTop;
            {action}
            return before !== scroller.scrollTop || scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight - 4;
        }}
    """


def scroll_list_to_top(page: Page) -> bool:
    try:
        page.evaluate(member_scroller_script("scroller.scrollTop = 0;"))
        human_pause(0.45, 0.75)
        return True
    except Exception:
        return False


def scroll_list_down(page: Page) -> bool:
    try:
        moved = page.evaluate(
            member_scroller_script(
                "scroller.scrollBy({ top: Math.max(360, Math.floor(scroller.clientHeight * 0.85)), behavior: 'smooth' });"
            )
        )
        human_pause(0.65, 1.1)
        return bool(moved)
    except Exception:
        return False


def micro_human_action(page: Page):
    try:
        x = random.randint(430, 1050)
        y = random.randint(180, 720)
        page.mouse.move(x, y, steps=random.randint(3, 9))
    except Exception:
        pass


def get_first_unprocessed(page: Page, processed: set[str], log=None):
    try:
        rows = page.locator(MEMBER_ROW)
        count = min(rows.count(), 120)
        for index in range(count):
            element = rows.nth(index)
            try:
                if not element.is_visible():
                    continue
                box = element.bounding_box()
                if not box or box["x"] < 300:
                    continue
                full_text = element.inner_text().strip()
            except Exception:
                continue

            name = full_text.split("\n")[0].strip()
            if not name or name.lower() in SKIP_TEXTS:
                continue
            if "Профиль заблокирован" in full_text:
                processed.add(name)
                if log:
                    log(f"   ⛔ «{name}» пропущен (профиль заблокирован)")
                continue
            if name not in processed:
                return element, name
    except Exception:
        pass
    return None, None


def smooth_scroll_to_element(element) -> bool:
    try:
        element.scroll_into_view_if_needed()
        human_pause(*PAUSE_BEFORE_CLICK)
        return True
    except Exception:
        return False


def click_avatar(page: Page, element) -> bool:
    try:
        box = element.bounding_box()
        if not box or box["x"] < 300:
            return False
        page.mouse.click(box["x"] + box["width"] * 0.20, box["y"] + box["height"] * 0.50)
        return True
    except Exception:
        return False


def my_chat_in_common(page: Page, my_chat_name: str) -> bool:
    try:
        panel = page.locator(MAIN_PANEL)
        if panel.count() == 0:
            return False
        return my_chat_name in panel.first.inner_text()
    except Exception:
        return False


def process_pass(
    page: Page,
    done: set[str],
    letter: str,
    label: str,
    target_chat_id: str,
    my_chat_name: str,
    log,
    seen: Optional[set[str]] = None,
    stop_flag=None,
    max_additions: Optional[int] = None,
    max_same: int = 8,
):
    if seen is None:
        seen = set()

    processed = set(done) | set(seen)
    missed = []
    added = 0
    skipped = 0
    same_name_streak = 0
    last_name = None
    end_streak = 0
    next_micro_action_at = random.randint(5, 10)
    iteration = 0

    while not stop_requested(stop_flag):
        if max_additions is not None and added >= max_additions:
            log(f"   🎯 Лимит добавлений за проход достигнут: {added}")
            break

        if not restore_state(page, target_chat_id, letter, log):
            log("   ⚠️ Не удалось восстановить чужой чат и вкладку участников")
            break

        iteration += 1
        if iteration >= next_micro_action_at:
            micro_human_action(page)
            next_micro_action_at = iteration + random.randint(5, 10)

        element, name = get_first_unprocessed(page, processed, log)

        if element is None:
            moved = scroll_list_down(page)
            if moved:
                end_streak = 0
                continue

            end_streak += 1
            if end_streak >= END_OF_LIST_RETRIES:
                log("   🏁 Конец списка: новых видимых участников нет")
                break

            log(f"   ⏳ Жду догрузку списка ({end_streak}/{END_OF_LIST_RETRIES})...")
            human_pause(0.8, LIST_SETTLE_TIMEOUT)
            continue

        end_streak = 0

        if name == last_name:
            same_name_streak += 1
            if same_name_streak >= max_same:
                log(f"   ⚠️ Застрял на «{name}» — перехожу дальше")
                processed.add(name)
                seen.add(name)
                missed.append(name)
                same_name_streak = 0
                last_name = None
                continue
        else:
            same_name_streak = 0
            last_name = name

        log(f"   👤 {name}...")
        smooth_scroll_to_element(element)

        element2 = None
        try:
            rows = page.locator(MEMBER_ROW)
            count = min(rows.count(), 120)
            for index in range(count):
                candidate = rows.nth(index)
                if not candidate.is_visible():
                    continue
                box = candidate.bounding_box()
                if not box or box["x"] < 300:
                    continue
                text = candidate.inner_text().strip().split("\n")[0].strip()
                if text == name:
                    element2 = candidate
                    break
        except Exception:
            pass

        if element2 is None:
            log(f"   ⚠️ «{name}» исчез после скролла")
            processed.add(name)
            seen.add(name)
            missed.append(name)
            continue

        url_before = page.url
        if not click_avatar(page, element2):
            processed.add(name)
            seen.add(name)
            missed.append(name)
            continue

        human_pause(0.3, 0.65)

        try:
            page.wait_for_url(lambda url: url != url_before, timeout=4000)
        except Exception:
            processed.add(name)
            seen.add(name)
            missed.append(name)
            restore_state(page, target_chat_id, letter, log)
            continue

        if not in_member_profile(page):
            processed.add(name)
            seen.add(name)
            missed.append(name)
            restore_state(page, target_chat_id, letter, log)
            continue

        human_pause(1.1, 1.9)

        if my_chat_in_common(page, my_chat_name):
            log(f"   ⏩ «{name}» уже в вашем чате")
            skipped += 1
            processed.add(name)
            seen.add(name)
            press_back(page)
            human_pause(0.15, 0.35)
            restore_state(page, target_chat_id, letter, log)
            continue

        add_button = page.locator(ADD_CONTACT_BTN)
        if add_button.count() == 0 or not add_button.first.is_visible():
            add_button = page.locator("button:has-text('В контакты'), button:has-text('Add contact')")

        if add_button.count() == 0 or not add_button.first.is_visible():
            log(f"   — «{name}» кнопки нет (бот/удалён/заблокирован/контакт)")
            processed.add(name)
            seen.add(name)
            press_back(page)
            human_pause(0.15, 0.35)
            restore_state(page, target_chat_id, letter, log)
            continue

        add_button.first.click()
        human_pause(0.65, 1.1)

        save_button = page.locator(SAVE_BTN)
        if save_button.count() == 0 or not save_button.first.is_visible():
            save_button = page.locator("button:has-text('Сохранить'), button:has-text('Save')")

        if save_button.count() > 0 and save_button.first.is_visible():
            save_button.first.click()
            human_pause(0.3, 0.6)
            added += 1
            done.add(name)
            save_progress(done, target_chat_id)
            log(f"   ✅ [{len(done)}] «{name}» — добавлен")
            human_pause(*PAUSE_AFTER_ADD)
        else:
            log(f"   ⚠️ «{name}» — «Сохранить» не появилась")
            missed.append(name)

        processed.add(name)
        seen.add(name)
        press_back(page)
        human_pause(0.15, 0.35)
        restore_state(page, target_chat_id, letter, log)

    log(f"   ✔ {label}: +{added} добавлено | {skipped} уже в чате | {len(missed)} пропущено")
    return added, missed


def run(
    page: Page,
    target_chat_id: str = TARGET_CHAT_ID,
    progress_callback: Optional[Callable[[str], None]] = None,
    stop_flag=None,
    max_additions: Optional[int] = None,
    my_chat_name: str = MY_CHAT_NAME,
):
    log = make_logger(progress_callback)
    done = load_progress(target_chat_id)
    seen_this_run = set()
    total_added = 0

    log(f"📂 Уже добавлено из этого источника: {len(done)}")
    log(f"🔍 Фильтр вашего чата: «{my_chat_name}»")

    go_to_target_chat(page, target_chat_id, log)
    if not open_panel(page):
        log("❌ Не удалось открыть панель чужого чата")
        return 0
    ensure_members_tab(page)

    log("\n" + "═" * 52)
    log("📋 ПРОХОД 1: все участники без фильтра")
    log("═" * 52)

    type_search(page, "")
    scroll_list_to_top(page)

    added, _ = process_pass(
        page,
        done,
        letter="",
        label="Проход 1",
        target_chat_id=target_chat_id,
        my_chat_name=my_chat_name,
        log=log,
        seen=seen_this_run,
        stop_flag=stop_flag,
        max_additions=max_additions,
    )
    total_added += added

    if max_additions is not None and total_added >= max_additions:
        log(f"\n🎉 Готово! Добавлено за сессию: {total_added}")
        return total_added

    log("\n" + "═" * 52)
    log("📋 ПРОХОД 2: по буквам А-Я, A-Z")
    log("═" * 52)

    for letter in LETTERS:
        if stop_requested(stop_flag):
            break
        if max_additions is not None and total_added >= max_additions:
            break

        log(f"\n{'─' * 50}")
        log(f"🔤 Буква «{letter}»")

        if not restore_state(page, target_chat_id, letter, log):
            log("   ❌ Не удалось открыть участников — пропускаю букву")
            continue

        scroll_list_to_top(page)

        remaining_limit = None
        if max_additions is not None:
            remaining_limit = max(0, max_additions - total_added)

        added, _ = process_pass(
            page,
            done,
            letter=letter,
            label=f"«{letter}»",
            target_chat_id=target_chat_id,
            my_chat_name=my_chat_name,
            log=log,
            seen=seen_this_run,
            stop_flag=stop_flag,
            max_additions=remaining_limit,
        )
        total_added += added

    log(f"\n🎉 Готово! Добавлено за сессию: {total_added}. Всего в прогрессе: {len(done)}")
    return total_added


def wait_for_login(page: Page, log, timeout: int = 120) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            page.wait_for_selector("aside, nav, main", timeout=1000)
            return True
        except Exception:
            log("⏳ Жду загрузку Max/авторизацию...")
            time.sleep(1)
    return False


def main():
    log = make_logger()
    log(f"🌐 Запуск. Сессия: {SESSION_DIR}")
    log(f"🔍 Фильтр: «{MY_CHAT_NAME}»")
    os.makedirs(SESSION_DIR, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch_persistent_context(
            user_data_dir=SESSION_DIR,
            headless=False,
            locale="ru-RU",
            viewport={"width": 1280, "height": 800},
            slow_mo=0,
        )
        page = browser.pages[0] if browser.pages else browser.new_page()

        try:
            page.goto(target_url(TARGET_CHAT_ID), wait_until="domcontentloaded")
            if not wait_for_login(page, log):
                log("❌ Max не загрузился/авторизация не завершена")
                return
            run(page)
        except KeyboardInterrupt:
            log("\n⚠️ Остановлено. Прогресс сохранён.")
        except Exception:
            log(f"❌ Ошибка:\n{traceback.format_exc()}")
        finally:
            browser.close()


if __name__ == "__main__":
    main()
