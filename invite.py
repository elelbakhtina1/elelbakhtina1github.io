import json
import os
import random
import re
import time
from pathlib import Path
from typing import Callable, Optional
from urllib.parse import quote

from playwright.sync_api import Page

BASE_DIR = Path(__file__).resolve().parent
INVITED_FILE = str(BASE_DIR / "invited_ids.json")

MIN_BATCH = 7
MAX_BATCH = 24
NORMAL_SESSION_PAUSE = 40
SINGLE_SESSION_PAUSE = 5

CHAT_HEADER_EXACT = "button.main.svelte-1hrr6vf.content--clickable"
ADD_MEMBER_EXACT = (
    "#app > div.container.svelte-12qhfyh > div.app.app--mainActive.svelte-1aijhs3 > main > div > "
    "div.layout.svelte-zkp0ld.absolute > div.cropped.svelte-18b7i7k > div.scrollable.svelte-18b7i7k > "
    "div > div > div > div.wrapper.svelte-13fay8c > div.content.svelte-13fay8c > button:nth-child(2) > "
    "span.content.svelte-1sxmrz > span"
)
CONFIRM_BTN_EXACT = "dialog div.modalActionsWrapper button:has-text('Добавить')"
CONFIRM_BTN_FALLBACK = "dialog button:has-text('Добавить'), dialog button:has-text('Add')"
ADD_MEMBER_FALLBACK = (
    "button:has-text('Добавить участника'), "
    "button:has-text('Добавить участников'), "
    "button:has-text('Add member'), "
    "button:has-text('Add members')"
)
MEMBER_COUNT_SELECTOR = "main :has-text('участ'), header span:has-text('участ')"
CONTACT_ROW_SELECTOR = (
    "dialog li, dialog [role='option'], dialog [data-peer-id], "
    "dialog div[role='presentation'].item, dialog button.cell--clickable"
)
CONTACT_CHECKBOX_SELECTOR = "span.after.svelte-1sxmrz > label, label, input[type='checkbox']"


def chat_url(chat_id: str) -> str:
    cid = str(chat_id).strip()
    if cid.startswith("http://") or cid.startswith("https://"):
        return cid
    return f"https://web.max.ru/im/chat/{quote(cid, safe='-')}"


def human_pause(min_sec: float, max_sec: Optional[float] = None):
    if max_sec is None:
        max_sec = min_sec * 1.25
    time.sleep(random.uniform(min_sec, max_sec))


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


def load_invited() -> set[str]:
    try:
        with open(INVITED_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
        return {str(item) for item in data}
    except Exception:
        return set()


def save_invited(invited: set[str]):
    with open(INVITED_FILE, "w", encoding="utf-8") as file:
        json.dump(sorted(invited), file, ensure_ascii=False, indent=2)


def open_chat(page: Page, chat_id: str, log):
    url = chat_url(chat_id)
    log(f"🌐 Открываю чат {chat_id}...")
    page.goto(url, wait_until="domcontentloaded")
    human_pause(1.5, 2.4)
    try:
        page.wait_for_selector(
            f"{CHAT_HEADER_EXACT}, {ADD_MEMBER_EXACT}, {ADD_MEMBER_FALLBACK}, main",
            timeout=30000,
        )
        log("✅ Чат загружен")
    except Exception:
        log("⚠️ Элементы чата не появились сразу, продолжаю проверку")


def visible(locator) -> bool:
    try:
        return locator.count() > 0 and locator.first.is_visible()
    except Exception:
        return False


def ensure_chat_active(page: Page, log) -> bool:
    deadline = time.time() + 20
    while time.time() < deadline:
        exact = page.locator(ADD_MEMBER_EXACT)
        fallback = page.locator(ADD_MEMBER_FALLBACK)
        if visible(exact) or visible(fallback):
            return True

        header = page.locator(CHAT_HEADER_EXACT)
        if visible(header):
            try:
                header.first.click()
                human_pause(0.8, 1.3)
                continue
            except Exception:
                pass

        try:
            page.mouse.click(650, 65)
        except Exception:
            pass
        human_pause(0.8, 1.2)

    log("❌ Кнопка «Добавить участника» не найдена")
    return False


def open_invite_modal(page: Page, log) -> bool:
    if page.locator("dialog").count() > 0:
        try:
            page.wait_for_selector(CONTACT_ROW_SELECTOR, timeout=5000)
            return True
        except Exception:
            page.keyboard.press("Escape")
            human_pause(0.4, 0.7)

    if not ensure_chat_active(page, log):
        return False

    button = page.locator(ADD_MEMBER_EXACT).first
    if button.count() == 0 or not button.is_visible():
        button = page.locator(ADD_MEMBER_FALLBACK).first
    if button.count() == 0 or not button.is_visible():
        log("❌ Кнопка «Добавить участника» не найдена")
        return False

    log("👆 Открываю окно добавления участников")
    try:
        button.click()
    except Exception:
        button.click(force=True)

    try:
        page.wait_for_selector("dialog", timeout=10000)
        page.wait_for_selector(CONTACT_ROW_SELECTOR, timeout=10000)
        human_pause(0.7, 1.1)
        log("✅ Список контактов открыт")
        return True
    except Exception:
        log("❌ Список контактов не загрузился")
        return False


def extract_contact_id(row, fallback_index: int) -> str:
    for attr in ("data-peer-id", "data-id", "data-user-id"):
        try:
            value = row.get_attribute(attr)
            if value:
                return value.strip()
        except Exception:
            pass
    try:
        text = row.inner_text().strip()
    except Exception:
        text = ""
    first_line = text.split("\n")[0].strip()
    return first_line or f"row-{fallback_index}"


def get_visible_contact_rows(page: Page):
    rows = page.locator(CONTACT_ROW_SELECTOR)
    visible_rows = []
    try:
        count = min(rows.count(), 80)
    except Exception:
        return visible_rows
    for index in range(count):
        row = rows.nth(index)
        try:
            if not row.is_visible():
                continue
            text = row.inner_text().strip().lower()
            if not text or "добавить" in text and "участ" in text:
                continue
            visible_rows.append((index, row))
        except Exception:
            continue
    return visible_rows


def scroll_contacts(page: Page) -> bool:
    try:
        moved = page.evaluate(
            """
            () => {
                const modal = document.querySelector('dialog');
                if (!modal) return false;
                const rows = Array.from(modal.querySelectorAll("li, [role='option'], [data-peer-id], div[role='presentation'].item, button.cell--clickable"));
                let scroller = null;
                for (const row of rows) {
                    let node = row.parentElement;
                    while (node && node !== modal) {
                        const style = window.getComputedStyle(node);
                        if ((style.overflowY === 'auto' || style.overflowY === 'scroll') && node.scrollHeight > node.clientHeight + 8) {
                            scroller = node;
                            break;
                        }
                        node = node.parentElement;
                    }
                    if (scroller) break;
                }
                scroller = scroller || modal.querySelector('.scrollable, [class*="scrollable"]');
                if (!scroller) return false;
                const before = scroller.scrollTop;
                scroller.scrollBy({ top: Math.max(320, Math.floor(scroller.clientHeight * 0.85)), behavior: 'smooth' });
                return scroller.scrollTop !== before || scroller.scrollTop + scroller.clientHeight < scroller.scrollHeight - 4;
            }
            """
        )
        human_pause(0.8, 1.3)
        return bool(moved)
    except Exception:
        return False


def click_contact_checkbox(row) -> bool:
    try:
        row.scroll_into_view_if_needed()
    except Exception:
        pass
    human_pause(0.45, 0.9)

    checkbox = row.locator(CONTACT_CHECKBOX_SELECTOR).first
    if checkbox.count() > 0 and checkbox.is_visible():
        try:
            checkbox.click()
            return True
        except Exception:
            try:
                checkbox.click(force=True)
                return True
            except Exception:
                pass

    try:
        row.click()
        return True
    except Exception:
        try:
            row.click(force=True)
            return True
        except Exception:
            return False


def confirm_invite(page: Page, log) -> bool:
    button = page.locator(CONFIRM_BTN_EXACT).first
    if button.count() == 0 or not button.is_visible():
        button = page.locator(CONFIRM_BTN_FALLBACK).first
    if button.count() == 0 or not button.is_visible():
        log("❌ Кнопка подтверждения «Добавить» не найдена")
        return False

    try:
        button.click(force=True)
        human_pause(1.5, 2.4)
        try:
            page.wait_for_selector("dialog", state="detached", timeout=8000)
        except Exception:
            page.keyboard.press("Escape")
        return True
    except Exception as error:
        log(f"❌ Ошибка при подтверждении: {error}")
        return False


def parse_member_count(text: str) -> Optional[int]:
    match = re.search(r"([\d\s]+)\s+(?:участ|participant|member)", text, flags=re.IGNORECASE)
    if not match:
        return None
    digits = re.sub(r"\D", "", match.group(1))
    return int(digits) if digits else None


def get_member_count(page: Page) -> Optional[int]:
    selectors = [
        "main header",
        CHAT_HEADER_EXACT,
        MEMBER_COUNT_SELECTOR,
        "body",
    ]
    for selector in selectors:
        try:
            locator = page.locator(selector)
            count = min(locator.count(), 12)
            for index in range(count):
                element = locator.nth(index)
                if not element.is_visible():
                    continue
                parsed = parse_member_count(element.inner_text())
                if parsed is not None:
                    return parsed
        except Exception:
            continue
    return None


def choose_batch_size(
    mode: str,
    target_total: Optional[int],
    total_added: int,
    first_normal_batch: bool,
) -> int:
    remaining = None if target_total is None else max(0, target_total - total_added)
    if remaining == 0:
        return 0
    if mode == "single":
        return 1 if remaining is None else min(1, remaining)
    if mode == "eco":
        upper = 7 if remaining is None else min(7, remaining)
        return random.randint(1, max(1, upper))
    upper = MAX_BATCH if remaining is None else min(MAX_BATCH, remaining)
    if first_normal_batch:
        return upper
    if upper < MIN_BATCH:
        return upper
    return random.randint(MIN_BATCH, upper)


def run(
    page: Page,
    chat_id: str,
    progress_callback: Optional[Callable[[str], None]] = None,
    stop_flag=None,
    target_total: Optional[int] = None,
):
    log = make_logger(progress_callback)
    invited = load_invited()
    total_selected = 0
    total_verified_added = 0
    real_count_available = True
    mode = "normal"
    first_normal_batch = True

    open_chat(page, chat_id, log)
    initial_members = get_member_count(page)
    if initial_members is None:
        real_count_available = False
        initial_members = 0
        log("⚠️ Реальное стартовое количество участников не удалось прочитать")
    else:
        log(f"👥 Было участников: {initial_members}")

    current_members = initial_members

    while not stop_requested(stop_flag):
        batch_limit = choose_batch_size(mode, target_total, total_verified_added, first_normal_batch)
        if batch_limit <= 0:
            break

        label = {
            "normal": "обычный режим",
            "eco": "эко-режим",
            "single": "режим по одному",
        }[mode]
        log(f"🔄 Новая сессия: {label}, отмечаю до {batch_limit} участников")

        if not open_invite_modal(page, log):
            log("⚠️ Не удалось открыть окно приглашения, останавливаю процесс")
            break

        selected_now: set[str] = set()
        attempts_without_new = 0
        seen_in_modal: set[str] = set()

        while (
            len(selected_now) < batch_limit
            and attempts_without_new < 6
            and not stop_requested(stop_flag)
        ):
            rows = get_visible_contact_rows(page)
            if not rows:
                if not scroll_contacts(page):
                    attempts_without_new += 1
                continue

            random.shuffle(rows)
            added_this_loop = 0
            for index, row in rows:
                if len(selected_now) >= batch_limit or stop_requested(stop_flag):
                    break

                contact_id = extract_contact_id(row, index)
                if (
                    not contact_id
                    or contact_id in invited
                    or contact_id in selected_now
                    or contact_id in seen_in_modal
                ):
                    continue

                seen_in_modal.add(contact_id)
                if click_contact_checkbox(row):
                    selected_now.add(contact_id)
                    added_this_loop += 1
                    log(f"   ✅ Отмечен: {contact_id}")
                    human_pause(0.75, 1.8)
                else:
                    log(f"   ⚠️ Не удалось отметить: {contact_id}")

            attempts_without_new = 0 if added_this_loop else attempts_without_new + 1
            if len(selected_now) < batch_limit:
                if not scroll_contacts(page):
                    attempts_without_new += 1

        if not selected_now:
            log("— Доступных контактов для отметки больше нет")
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
            break

        before_round = get_member_count(page)
        if before_round is None:
            before_round = current_members if real_count_available else None

        total_selected += len(selected_now)
        if not confirm_invite(page, log):
            log("❌ Подтверждение не сработало, процесс остановлен")
            break

        invited.update(selected_now)
        save_invited(invited)

        human_pause(2.0, 3.2)
        after_round = get_member_count(page)
        if before_round is not None and after_round is not None:
            round_added = max(0, after_round - before_round)
            total_verified_added += round_added
            current_members = after_round
            real_count_available = True
            log(f"📊 В сессии отмечено: {len(selected_now)}; реально добавилось: {round_added}")
            log(f"👥 Было: {before_round}; стало: {after_round}")
        else:
            round_added = 0
            real_count_available = False
            log(f"⚠️ В сессии отмечено: {len(selected_now)}; реальное число участников прочитать не удалось")

        if mode == "normal" and len(selected_now) >= MAX_BATCH and round_added == 0:
            mode = "eco"
            log("⚠️ Из 24 участников не добавился никто. Перехожу в эко-режим 1–7.")
        elif mode == "eco" and round_added <= 1:
            mode = "single"
            log("🔒 Эко-режим дал 0–1 добавление. Дальше добавляю только по одному.")

        first_normal_batch = False

        if target_total is not None and total_verified_added >= target_total:
            log(f"🎯 Цель достигнута: {target_total}")
            break

        if not stop_requested(stop_flag):
            pause = SINGLE_SESSION_PAUSE if mode == "single" else NORMAL_SESSION_PAUSE
            log(f"⏸ Пауза {pause} сек. Остаюсь в этом чате, браузер не закрываю.")
            time.sleep(pause)

    final_members = get_member_count(page)
    if final_members is not None and real_count_available:
        total_verified_added = max(0, final_members - initial_members)

    log("=" * 46)
    log("📌 ПОЛНЫЙ ОТЧЁТ")
    log(f"   Было участников: {initial_members if real_count_available else 'не удалось проверить'}")
    log(f"   Отмечено/попыток добавить: {total_selected}")
    log(f"   Реально добавилось: {total_verified_added if real_count_available else 'не удалось проверить'}")
    log(f"   Стало участников: {final_members if final_members is not None else 'не удалось проверить'}")
    log("=" * 46)
    return total_verified_added if real_count_available else total_selected


if __name__ == "__main__":
    from playwright.sync_api import sync_playwright
    import sys

    if len(sys.argv) < 2:
        print("Использование: python invite.py <chat_id> [target_total]")
        sys.exit(1)

    chat_id_arg = sys.argv[1]
    target = int(sys.argv[2]) if len(sys.argv) > 2 else None
    session_dir = str(Path.home() / "max_tool_session")
    os.makedirs(session_dir, exist_ok=True)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch_persistent_context(
            user_data_dir=session_dir,
            headless=False,
            locale="ru-RU",
            viewport={"width": 1280, "height": 800},
        )
        page_obj = browser.pages[0] if browser.pages else browser.new_page()
        try:
            run(page_obj, chat_id=chat_id_arg, target_total=target)
            print("\nБраузер оставлен открытым. Нажмите Ctrl+C в консоли, когда захотите закрыть.")
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
        finally:
            browser.close()
