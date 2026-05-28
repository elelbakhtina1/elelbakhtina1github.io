import json
import shutil
import sys
import threading
import time
import traceback
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from playwright.sync_api import sync_playwright
from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QGraphicsDropShadowEffect,
    QGraphicsOpacityEffect,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import add_contacts
import delete_contacts
import invite

APP_DIR = Path(__file__).resolve().parent
DATA_DIR = APP_DIR / "data"
CONFIG_FILE = DATA_DIR / "settings.json"
SESSIONS_DIR = Path.home() / "max_tool_sessions"


@dataclass
class Account:
    name: str = "default"
    phone: str = ""
    status: str = "не проверен"
    proxy: str = ""


@dataclass
class Proxy:
    address: str = ""
    proxy_type: str = "http"
    status: str = "не проверен"


@dataclass
class OwnChat:
    name: str = ""
    chat_id: str = ""


@dataclass
class SourceChat:
    chat_id: str = ""


@dataclass
class MonitorChat:
    chat_id: str = ""
    threshold: str = "95%"
    account: str = "default"
    source_chat_id: str = ""
    add_count: int = 100
    current_count: int = 0
    last_check: str = ""
    last_topup: str = ""
    reference_max: int = 0


@dataclass
class AppConfig:
    active_account: str = "default"
    selected_source_chat_id: str = ""
    selected_own_chat_id: str = ""
    selected_own_chat_name: str = ""
    auto_mode_enabled: bool = False
    rotate_accounts_enabled: bool = False
    schedule_enabled: bool = False
    schedule_times: str = ""
    schedule_runs_per_time: int = 1
    schedule_run_history: dict[str, int] = field(default_factory=dict)
    auto_topup_enabled: bool = False
    check_interval_minutes: int = 30
    language: str = "ru"
    sounds_enabled: bool = False
    accounts: list[Account] = field(default_factory=lambda: [Account()])
    proxies: list[Proxy] = field(default_factory=list)
    own_chats: list[OwnChat] = field(default_factory=list)
    source_chats: list[SourceChat] = field(default_factory=list)
    monitor_chats: list[MonitorChat] = field(default_factory=list)


class ConfigStore:
    def __init__(self, path: Path = CONFIG_FILE):
        self.path = path
        self.config = self.load()

    def load(self) -> AppConfig:
        if not self.path.exists():
            return AppConfig()
        with open(self.path, "r", encoding="utf-8") as file:
            data = json.load(file)

        accounts = [Account(**item) for item in data.get("accounts", [{"name": "default"}])]
        proxies = [Proxy(**item) for item in data.get("proxies", [])]
        own_chats = [OwnChat(**item) for item in data.get("own_chats", [])]
        source_chats = [SourceChat(**item) for item in data.get("source_chats", [])]

        legacy_source = data.get("selected_source_chat_id") or data.get("source_chat_id") or ""
        legacy_own_id = data.get("selected_own_chat_id") or data.get("own_chat_id") or ""
        legacy_own_name = data.get("selected_own_chat_name") or data.get("my_chat_name") or ""
        if legacy_source and not any(item.chat_id == legacy_source for item in source_chats):
            source_chats.append(SourceChat(legacy_source))
        if legacy_own_id and not any(item.chat_id == legacy_own_id for item in own_chats):
            own_chats.append(OwnChat(legacy_own_name, legacy_own_id))

        return AppConfig(
            active_account=data.get("active_account", "default"),
            selected_source_chat_id=legacy_source,
            selected_own_chat_id=legacy_own_id,
            selected_own_chat_name=legacy_own_name,
            auto_mode_enabled=data.get("auto_mode_enabled", False),
            rotate_accounts_enabled=data.get("rotate_accounts_enabled", False),
            schedule_enabled=data.get("schedule_enabled", False),
            schedule_times=data.get("schedule_times", ""),
            schedule_runs_per_time=int(data.get("schedule_runs_per_time", 1) or 1),
            schedule_run_history=data.get("schedule_run_history", {}),
            auto_topup_enabled=data.get("auto_topup_enabled", False),
            check_interval_minutes=data.get("check_interval_minutes", 30),
            language=data.get("language", "ru"),
            sounds_enabled=data.get("sounds_enabled", False),
            accounts=accounts or [Account()],
            proxies=proxies,
            own_chats=own_chats,
            source_chats=source_chats,
            monitor_chats=[MonitorChat(**item) for item in data.get("monitor_chats", [])],
        )

    def save(self):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with open(self.path, "w", encoding="utf-8") as file:
            json.dump(asdict(self.config), file, ensure_ascii=False, indent=2)


class BrowserWorker(QThread):
    log = pyqtSignal(str)
    finished_ok = pyqtSignal(str)
    failed = pyqtSignal(str)

    def __init__(
        self,
        action: str,
        account: Account,
        proxy: Optional[Proxy],
        payload: dict[str, Any],
        parent=None,
    ):
        super().__init__(parent)
        self.action = action
        self.account = account
        self.proxy = proxy
        self.payload = payload
        self.stop_event = threading.Event()

    def stop(self):
        self.stop_event.set()

    def progress(self, message: str):
        self.log.emit(message)

    def proxy_for_account(self, account: Account) -> Optional[dict[str, str]]:
        proxy_address = account.proxy
        if self.proxy and self.proxy.address and self.proxy.address == account.proxy:
            proxy_address = self.proxy.address
        return {"server": proxy_address} if proxy_address else None

    def open_context(self, playwright, account: Account):
        session_dir = SESSIONS_DIR / account.name
        session_dir.mkdir(parents=True, exist_ok=True)
        return playwright.chromium.launch_persistent_context(
            user_data_dir=str(session_dir),
            headless=False,
            locale="ru-RU",
            viewport={"width": 1280, "height": 800},
            proxy=self.proxy_for_account(account),
        )

    def wait_for_auth(self, page, timeout_seconds: int = 180) -> bool:
        self.progress("⏳ Жду авторизацию Max. Если аккаунт ещё не вошёл — войдите в открытом браузере, дальше всё продолжится само.")
        deadline = time.time() + timeout_seconds
        while not self.stop_event.is_set() and time.time() < deadline:
            try:
                if page.locator("nav, aside, input[placeholder*='Поиск'], input[placeholder*='Search']").count() > 0:
                    self.progress("✅ Авторизация подтверждена автоматически")
                    return True
            except Exception:
                pass
            time.sleep(1)
        return False

    def run_action_in_page(self, page, action: str, payload: dict[str, Any]) -> int:
        if action == "add":
            return add_contacts.run(
                page,
                target_chat_id=payload["target_chat_id"],
                progress_callback=self.progress,
                stop_flag=self.stop_event,
                max_additions=payload.get("max_additions"),
                my_chat_name=payload.get("my_chat_name", add_contacts.MY_CHAT_NAME),
            )
        if action == "invite":
            return invite.run(
                page,
                chat_id=payload["chat_id"],
                progress_callback=self.progress,
                stop_flag=self.stop_event,
                target_total=payload.get("max_invites"),
            )
        if action == "delete":
            return delete_contacts.run(
                page,
                max_deletions=payload["max_deletions"],
                progress_callback=self.progress,
                stop_flag=self.stop_event,
            )
        if action == "count":
            chat_id = payload["chat_id"]
            invite.open_chat(page, chat_id, self.progress)
            count = invite.get_member_count(page)
            self.progress(f"Текущее количество участников: {count if count is not None else 'не найдено'}")
            return count or 0
        if action == "topup":
            source_id = payload["source_chat_id"]
            chat_id = payload["chat_id"]
            add_count = payload["add_count"]
            self.progress("1/2: пополняю контакты")
            add_contacts.run(
                page,
                target_chat_id=source_id,
                progress_callback=self.progress,
                stop_flag=self.stop_event,
                max_additions=add_count,
                my_chat_name=payload.get("my_chat_name", add_contacts.MY_CHAT_NAME),
            )
            if self.stop_event.is_set():
                return 0
            self.progress("2/2: приглашаю в чат")
            return invite.run(
                page,
                chat_id=chat_id,
                progress_callback=self.progress,
                stop_flag=self.stop_event,
                target_total=payload.get("max_invites"),
            )
        raise ValueError(f"Неизвестное действие: {action}")

    def run_single(self, playwright):
        browser = self.open_context(playwright, self.account)
        try:
            page = browser.pages[0] if browser.pages else browser.new_page()
            page.goto("https://web.max.ru/", wait_until="domcontentloaded")
            if not self.wait_for_auth(page):
                raise TimeoutError("Таймаут ожидания входа в аккаунт")
            result = self.run_action_in_page(page, self.action, self.payload)
            titles = {
                "add": "Добавление завершено",
                "invite": "Приглашение завершено",
                "delete": "Удаление завершено",
                "topup": "Авто-пополнение завершено",
                "count": "Проверка завершена",
            }
            self.finished_ok.emit(f"{titles.get(self.action, 'Операция завершена')}: {result}")
        finally:
            browser.close()

    def account_from_payload(self, name: str) -> Account:
        for item in self.payload.get("accounts", []):
            if item.get("name") == name:
                return Account(**item)
        return self.account

    def run_auto(self, playwright):
        sources = [item for item in self.payload.get("source_chats", []) if item.get("chat_id")]
        own_chats = [item for item in self.payload.get("own_chats", []) if item.get("chat_id")]
        if not sources:
            raise ValueError("В авто-режиме нет сохранённых ID чужих чатов")
        if not own_chats:
            raise ValueError("В авто-режиме нет сохранённых ваших чатов с названием и ID")

        rotate_accounts = self.payload.get("rotate_accounts", False)
        account_names = [item.get("name") for item in self.payload.get("accounts", []) if item.get("name")]
        if not rotate_accounts or not account_names:
            account_names = [self.account.name]

        completed = 0
        for index, source in enumerate(sources):
            if self.stop_event.is_set():
                break

            own = own_chats[index % len(own_chats)]
            account = self.account_from_payload(account_names[index % len(account_names)])
            self.progress("═" * 54)
            self.progress(
                f"🤖 AUTO {index + 1}/{len(sources)} | аккаунт: {account.name} | "
                f"чужой чат: {source['chat_id']} | ваш чат: {own.get('name') or own['chat_id']} ({own['chat_id']})"
            )

            browser = self.open_context(playwright, account)
            try:
                page = browser.pages[0] if browser.pages else browser.new_page()
                page.goto("https://web.max.ru/", wait_until="domcontentloaded")
                if not self.wait_for_auth(page):
                    raise TimeoutError(f"Аккаунт {account.name}: таймаут ожидания входа")

                self.progress("1/3: добавляю участников чужого чата в контакты")
                added = add_contacts.run(
                    page,
                    target_chat_id=source["chat_id"],
                    progress_callback=self.progress,
                    stop_flag=self.stop_event,
                    max_additions=self.payload.get("add_limit"),
                    my_chat_name=own.get("name") or add_contacts.MY_CHAT_NAME,
                )
                if self.stop_event.is_set():
                    break

                self.progress(f"2/3: приглашаю контакты в ваш чат, добавлено в контакты: {added}")
                invited = invite.run(
                    page,
                    chat_id=own["chat_id"],
                    progress_callback=self.progress,
                    stop_flag=self.stop_event,
                    target_total=self.payload.get("invite_limit"),
                )
                if self.stop_event.is_set():
                    break

                self.progress(f"3/3: очищаю контакты после приглашения, приглашено: {invited}")
                deleted = delete_contacts.run(
                    page,
                    max_deletions=self.payload.get("delete_limit", 500),
                    progress_callback=self.progress,
                    stop_flag=self.stop_event,
                )
                completed += 1
                self.progress(f"✅ Цикл завершён: контакты +{added}, приглашено {invited}, удалено {deleted}")
            finally:
                browser.close()

        self.finished_ok.emit(f"Авто-режим завершён. Циклов выполнено: {completed}/{len(sources)}")

    def run(self):
        try:
            with sync_playwright() as playwright:
                if self.action == "auto":
                    self.run_auto(playwright)
                else:
                    self.run_single(playwright)
        except Exception:
            self.failed.emit(traceback.format_exc())


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.store = ConfigStore()
        self.worker: Optional[BrowserWorker] = None
        self._animating_tab: Optional[QWidget] = None
        self._syncing_chat_fields = False
        self.setWindowTitle("Max Auto Tool — Modern Glass")
        self.resize(1350, 850)
        self.build_ui()
        self.apply_style()
        self.populate_tables()
        self.refresh_quick_controls()

        self.monitor_timer = QTimer(self)
        self.monitor_timer.timeout.connect(self.refresh_monitoring)
        self.schedule_timer = QTimer(self)
        self.schedule_timer.timeout.connect(self.check_schedule)
        self.schedule_timer.start(30_000)
        self.sync_timer()

    def build_ui(self):
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(25, 25, 25, 25)
        layout.setSpacing(20)

        title = QLabel("Max Auto Tool")
        title.setObjectName("title")
        subtitle = QLabel("Контакты → приглашения → удаление → авто-режим. Ручной «Продолжить» убран.")
        subtitle.setObjectName("subtitle")
        layout.addWidget(title)
        layout.addWidget(subtitle)

        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(self.animate_current_tab)
        self.tabs.addTab(self.functions_tab(), "⚙ Функции")
        self.tabs.addTab(self.accounts_tab(), "👤 Аккаунты и Прокси")
        self.tabs.addTab(self.chats_tab(), "💬 Чаты")
        self.tabs.addTab(self.settings_tab(), "📋 Настройки и Мониторинг")
        layout.addWidget(self.tabs)
        self.setCentralWidget(root)

    def combo(self, placeholder: str = "") -> QComboBox:
        combo = QComboBox()
        combo.setEditable(True)
        combo.setMaxVisibleItems(20)
        combo.lineEdit().setPlaceholderText(placeholder)
        return combo

    def functions_tab(self) -> QWidget:
        tab = QWidget()
        main_layout = QHBoxLayout(tab)
        main_layout.setSpacing(15)

        left_frame = self.create_shadow_frame()
        left_frame.setObjectName("glassFrame")
        left_layout = QVBoxLayout(left_frame)
        left_layout.setContentsMargins(25, 25, 25, 25)

        form = QFormLayout()
        form.setSpacing(10)
        form.setContentsMargins(0, 10, 0, 10)

        self.account_combo = QComboBox()
        self.source_chat_combo = self.combo("ID чужого чата")
        self.my_chat_name_combo = self.combo("Название вашего чата")
        self.own_chat_combo = self.combo("ID своего чата")

        self.source_chat_combo.currentTextChanged.connect(self.on_source_changed)
        self.my_chat_name_combo.currentTextChanged.connect(self.on_own_name_changed)
        self.own_chat_combo.currentTextChanged.connect(self.on_own_id_changed)

        self.delete_limit = QSpinBox()
        self.delete_limit.setRange(1, 10000)
        self.delete_limit.setValue(500)
        self.add_limit = QSpinBox()
        self.add_limit.setRange(1, 10000)
        self.add_limit.setValue(100)
        self.invite_limit = QSpinBox()
        self.invite_limit.setRange(1, 50000)
        self.invite_limit.setValue(100)

        self.auto_mode_checkbox = QCheckBox("Авто-режим: контакты → приглашение → удаление → следующий ID")
        self.auto_mode_checkbox.setChecked(self.store.config.auto_mode_enabled)
        self.rotate_accounts_checkbox = QCheckBox("В авто-режиме переключать аккаунты по порядку")
        self.rotate_accounts_checkbox.setChecked(self.store.config.rotate_accounts_enabled)
        self.schedule_checkbox = QCheckBox("Запускать по расписанию")
        self.schedule_checkbox.setChecked(self.store.config.schedule_enabled)
        self.schedule_times_input = QLineEdit(self.store.config.schedule_times)
        self.schedule_times_input.setPlaceholderText("Например: 09:00, 13:30, 22:10")
        self.schedule_runs_spin = QSpinBox()
        self.schedule_runs_spin.setRange(1, 100)
        self.schedule_runs_spin.setValue(self.store.config.schedule_runs_per_time)

        form.addRow("Аккаунт", self.account_combo)
        form.addRow("ID чужого чата", self.source_chat_combo)
        form.addRow("Название вашего чата", self.my_chat_name_combo)
        form.addRow("ID своего чата", self.own_chat_combo)
        form.addRow("Лимит добавления в контакты", self.add_limit)
        form.addRow("Лимит приглашений", self.invite_limit)
        form.addRow("Лимит удаления", self.delete_limit)
        form.addRow(self.auto_mode_checkbox)
        form.addRow(self.rotate_accounts_checkbox)
        form.addRow(self.schedule_checkbox)
        form.addRow("Время запусков", self.schedule_times_input)
        form.addRow("Сколько запусков на время", self.schedule_runs_spin)

        left_layout.addLayout(form)

        btn_layout = QGridLayout()
        buttons = [
            ("💾 Сохранить чаты", self.save_quick_settings, "Запомнит ID чужого чата и пару название+ID вашего чата."),
            ("🚀 Добавить", self.start_add, "Добавит участников чужого чата в контакты."),
            ("📨 Пригласить", self.start_invite, "Пригласит контакты в ваш чат."),
            ("🗑️ Удалить", self.start_delete, "Удалит контакты."),
            ("🤖 Начать авто", self.start_auto, "Запустит полный цикл по сохранённым ID."),
            ("⏹ Стоп", self.stop_worker, "Остановит текущую операцию."),
        ]
        for index, (text, slot, tooltip) in enumerate(buttons):
            style = "info_btn"
            if "Добавить" in text or "авто" in text:
                style = "success_btn"
            if "Удалить" in text:
                style = "danger_btn"
            if "Стоп" in text:
                style = "warning_btn"
            button = self.colored_button(text, tooltip, style)
            button.clicked.connect(slot)
            btn_layout.addWidget(button, index // 2, index % 2)
        left_layout.addLayout(btn_layout)
        left_layout.addStretch()

        right_frame = self.create_shadow_frame()
        right_frame.setObjectName("glassFrame")
        right_layout = QVBoxLayout(right_frame)
        right_layout.setContentsMargins(20, 20, 20, 20)

        log_toolbar = QHBoxLayout()
        log_label = QLabel("Лог выполнения")
        log_label.setObjectName("cardTitle")
        log_toolbar.addWidget(log_label)
        log_toolbar.addStretch()
        copy_btn = self.button("📋 Копировать", "Копировать лог")
        clear_btn = self.button("🗑️ Очистить", "Очистить лог")
        copy_btn.clicked.connect(lambda: QApplication.clipboard().setText(self.log_panel.toPlainText()))
        clear_btn.clicked.connect(self.log_panel_clear)
        log_toolbar.addWidget(copy_btn)
        log_toolbar.addWidget(clear_btn)
        right_layout.addLayout(log_toolbar)

        self.log_panel = QTextEdit()
        self.log_panel.setReadOnly(True)
        right_layout.addWidget(self.log_panel)

        main_layout.addWidget(left_frame, 1)
        main_layout.addWidget(right_frame, 3)
        return tab

    def accounts_tab(self) -> QWidget:
        tab = QWidget()
        layout = QGridLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(15)

        self.accounts_table = QTableWidget(0, 4)
        self.accounts_table.setHorizontalHeaderLabels(["Имя", "Номер", "Статус", "Прокси"])
        self.accounts_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.accounts_table.setDragDropMode(QTableWidget.DragDropMode.InternalMove)

        self.proxies_table = QTableWidget(0, 3)
        self.proxies_table.setHorizontalHeaderLabels(["Адрес", "Тип", "Статус"])
        self.proxies_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.proxies_table.setDragEnabled(True)

        accounts_card = self.table_card("👤 Аккаунты", self.accounts_table)
        proxies_card = self.table_card("🛡 Прокси", self.proxies_table)

        actions = QHBoxLayout()
        actions.setSpacing(10)
        for text, slot, tooltip in [
            ("➕ Добавить аккаунт", self.add_account_row, "Добавит строку аккаунта."),
            ("✖ Удалить аккаунт", self.delete_account_row, "Удалит выбранный аккаунт."),
            ("🔝 Сделать активным", self.set_active_account, "Переключит текущую сессию."),
            ("🔒 Закрыть сессии", self.close_sessions, "Закроет локальные сессии."),
            ("➕ Добавить прокси", self.add_proxy_row, "Добавит строку прокси."),
            ("✖ Удалить прокси", self.delete_proxy_row, "Удалит выбранный прокси."),
            ("💾 Сохранить", self.save_from_tables, "Запишет JSON-настройки."),
        ]:
            button = self.button(text, tooltip)
            button.clicked.connect(slot)
            actions.addWidget(button)

        layout.addWidget(accounts_card, 0, 0)
        layout.addWidget(proxies_card, 0, 1)
        layout.addLayout(actions, 1, 0, 1, 2)
        return tab

    def chats_tab(self) -> QWidget:
        tab = QWidget()
        layout = QGridLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(15)

        self.source_chats_table = QTableWidget(0, 1)
        self.source_chats_table.setHorizontalHeaderLabels(["ID чужого чата"])
        self.source_chats_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        self.own_chats_table = QTableWidget(0, 2)
        self.own_chats_table.setHorizontalHeaderLabels(["Название вашего чата", "ID вашего чата"])
        self.own_chats_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)

        source_card = self.table_card("📥 Чужие чаты-источники", self.source_chats_table)
        own_card = self.table_card("📤 Ваши чаты: название привязано к ID", self.own_chats_table)

        actions = QHBoxLayout()
        for text, slot, tooltip in [
            ("➕ Чужой ID", self.add_source_chat_row, "Добавит строку чужого ID."),
            ("✖ Удалить чужой ID", self.delete_source_chat_row, "Удалит выбранный чужой ID."),
            ("➕ Ваш чат", self.add_own_chat_row, "Добавит пару название+ID вашего чата."),
            ("✖ Удалить ваш чат", self.delete_own_chat_row, "Удалит выбранный ваш чат."),
            ("💾 Сохранить чаты", self.save_from_tables, "Сохранит списки и обновит выпадающие поля."),
        ]:
            button = self.button(text, tooltip)
            button.clicked.connect(slot)
            actions.addWidget(button)

        layout.addWidget(source_card, 0, 0)
        layout.addWidget(own_card, 0, 1)
        layout.addLayout(actions, 1, 0, 1, 2)
        return tab

    def settings_tab(self) -> QWidget:
        tab = QWidget()
        layout = QGridLayout(tab)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(15)

        settings_card = self.create_shadow_frame()
        settings_card.setObjectName("glassFrame")
        form = QFormLayout(settings_card)
        form.setContentsMargins(30, 30, 30, 30)

        self.auto_topup_checkbox = QCheckBox("Включить авто-пополнение по мониторингу")
        self.auto_topup_checkbox.setChecked(self.store.config.auto_topup_enabled)
        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(1, 1440)
        self.interval_spin.setValue(self.store.config.check_interval_minutes)
        self.language_combo = QComboBox()
        self.language_combo.addItems(["ru", "en"])
        self.language_combo.setCurrentText(self.store.config.language)
        self.sounds_checkbox = QCheckBox("Звуки")
        self.sounds_checkbox.setChecked(self.store.config.sounds_enabled)

        refresh_btn = self.button("🔄 Обновить сейчас", "Проверит количество участников.")
        refresh_btn.clicked.connect(self.refresh_monitoring)
        save_btn = self.button("💾 Сохранить настройки", "Сохранит настройки.")
        save_btn.clicked.connect(self.save_from_tables)

        form.addRow(self.auto_topup_checkbox)
        form.addRow("Интервал проверки, мин", self.interval_spin)
        form.addRow("Язык", self.language_combo)
        form.addRow(self.sounds_checkbox)
        form.addRow(refresh_btn, save_btn)

        self.monitor_table = QTableWidget(0, 8)
        self.monitor_table.setHorizontalHeaderLabels(
            ["ID", "Порог", "Аккаунт", "Источник", "Добавлять", "Текущее", "Проверка", "Пополнение"]
        )
        self.monitor_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        monitor_card = self.table_card("📊 Мониторинг чатов", self.monitor_table)

        monitor_actions = QHBoxLayout()
        add_chat = self.button("➕ Добавить чат", "Добавит строку.")
        del_chat = self.button("✖ Удалить чат", "Удалит строку.")
        add_chat.clicked.connect(self.add_monitor_row)
        del_chat.clicked.connect(self.delete_monitor_row)
        monitor_actions.addWidget(add_chat)
        monitor_actions.addWidget(del_chat)
        monitor_actions.addStretch()

        layout.addWidget(settings_card, 0, 0)
        layout.addWidget(monitor_card, 1, 0)
        layout.addLayout(monitor_actions, 2, 0)
        return tab

    def button(self, text: str, tooltip: str) -> QPushButton:
        button = QPushButton(text)
        button.setToolTip(tooltip)
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        button.setMinimumWidth(80)
        return button

    def colored_button(self, text: str, tooltip: str, style_type: str) -> QPushButton:
        button = self.button(text, tooltip)
        button.setObjectName(style_type)
        return button

    def create_shadow_frame(self) -> QFrame:
        frame = QFrame()
        frame.setObjectName("glassFrame")
        shadow = QGraphicsDropShadowEffect(frame)
        shadow.setBlurRadius(25)
        shadow.setColor(QColor(0, 0, 0, 100))
        shadow.setOffset(0, 8)
        frame.setGraphicsEffect(shadow)
        return frame

    def table_card(self, title: str, table: QTableWidget) -> QFrame:
        card = self.create_shadow_frame()
        card.setObjectName("glassFrame")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 20, 20, 20)
        label = QLabel(title)
        label.setObjectName("cardTitle")
        layout.addWidget(label)
        layout.addWidget(table)
        return card

    def apply_style(self):
        self.setStyleSheet("""
            QMainWindow {
                background-color: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 #1a1a2e, stop:1 #16213e);
            }
            QFrame#glassFrame {
                background-color: rgba(255, 255, 255, 0.08);
                border: 1px solid rgba(255, 255, 255, 0.1);
                border-radius: 18px;
            }
            QLineEdit, QSpinBox, QComboBox {
                background-color: rgba(0, 0, 0, 0.4);
                border: 1px solid rgba(255, 255, 255, 0.15);
                border-radius: 10px;
                padding: 8px 12px;
                color: #ffffff;
                font-family: "Segoe UI";
                font-size: 14px;
            }
            QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
                border: 1px solid #6ac8ff;
            }
            QTableWidget {
                background-color: rgba(0, 0, 0, 0.3);
                border-radius: 12px;
                border: 1px solid rgba(255, 255, 255, 0.08);
                gridline-color: rgba(255, 255, 255, 0.05);
                color: #e0e0e0;
            }
            QHeaderView::section {
                background-color: rgba(255, 255, 255, 0.08);
                border: none;
                border-bottom: 1px solid rgba(255, 255, 255, 0.1);
                color: #c0c0c0;
                padding: 10px;
                font-weight: 600;
                font-size: 13px;
            }
            QTableWidget::item {
                padding: 6px;
            }
            QTableWidget::item:selected {
                background-color: rgba(79, 195, 247, 0.3);
            }
            QPushButton {
                background-color: rgba(255, 255, 255, 0.12);
                border: none;
                border-radius: 8px;
                color: white;
                padding: 8px 16px;
                font-weight: 600;
                font-size: 13px;
            }
            QPushButton:hover {
                background-color: rgba(255, 255, 255, 0.25);
            }
            QPushButton:pressed {
                background-color: rgba(255, 255, 255, 0.35);
            }
            QPushButton#success_btn { background-color: #00c853; }
            QPushButton#success_btn:hover { background-color: #00e676; }
            QPushButton#danger_btn { background-color: #d32f2f; }
            QPushButton#danger_btn:hover { background-color: #f44336; }
            QPushButton#warning_btn { background-color: #f57c00; }
            QPushButton#warning_btn:hover { background-color: #ff9800; }
            QPushButton#info_btn { background-color: #0288d1; }
            QPushButton#info_btn:hover { background-color: #03a9f4; }
            QTabWidget::pane {
                border: 0;
                background: transparent;
            }
            QTabBar::tab {
                padding: 12px 28px;
                margin-right: 8px;
                border-radius: 30px;
                background: rgba(255, 255, 255, 0.08);
                color: #b0b0b0;
                font-weight: 600;
            }
            QTabBar::tab:selected {
                background: rgba(255, 255, 255, 0.2);
                color: #ffffff;
                font-weight: 700;
            }
            QCheckBox {
                color: #e0e0e0;
                font-weight: 500;
            }
            QCheckBox::indicator {
                width: 18px;
                height: 18px;
                border: 1px solid rgba(255,255,255,0.4);
                border-radius: 4px;
                background: rgba(255,255,255,0.1);
            }
            QCheckBox::indicator:checked {
                background: #00c853;
                border: 1px solid #00c853;
            }
            QComboBox QAbstractItemView {
                background: #1e1e2f;
                border-radius: 8px;
                color: white;
                selection-background-color: #0288d1;
            }
            QTextEdit {
                background: rgba(0, 0, 0, 0.6);
                border: 1px solid rgba(255, 255, 255, 0.05);
                border-radius: 12px;
                color: #00e676;
                font-family: "Consolas", "Courier New", monospace;
                font-size: 13px;
                padding: 10px;
            }
            #cardTitle {
                color: #ffffff;
                font-size: 16px;
                font-weight: 700;
                background: transparent;
                padding-bottom: 10px;
            }
            #title {
                font-size: 38px;
                font-weight: 800;
                color: #ffffff;
                letter-spacing: -1px;
                background: transparent;
            }
            #subtitle {
                color: rgba(255,255,255,0.7);
                font-size: 15px;
                background: transparent;
                padding-bottom: 10px;
            }
        """)

    def animate_current_tab(self, index: int):
        widget = self.tabs.widget(index)
        if not widget:
            return
        if self._animating_tab and self._animating_tab is not widget:
            self._animating_tab.setGraphicsEffect(None)
        self._animating_tab = widget
        effect = QGraphicsOpacityEffect(widget)
        widget.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", self)
        animation.setDuration(220)
        animation.setStartValue(0.25)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        animation.finished.connect(lambda: widget.setGraphicsEffect(None))
        animation.start(QPropertyAnimation.DeletionPolicy.DeleteWhenStopped)

    def populate_tables(self):
        self.accounts_table.setRowCount(0)
        for account in self.store.config.accounts:
            self.append_row(self.accounts_table, [account.name, account.phone, account.status, account.proxy])
        self.proxies_table.setRowCount(0)
        for proxy in self.store.config.proxies:
            self.append_row(self.proxies_table, [proxy.address, proxy.proxy_type, proxy.status])
        self.source_chats_table.setRowCount(0)
        for source in self.store.config.source_chats:
            self.append_row(self.source_chats_table, [source.chat_id])
        self.own_chats_table.setRowCount(0)
        for chat in self.store.config.own_chats:
            self.append_row(self.own_chats_table, [chat.name, chat.chat_id])
        self.monitor_table.setRowCount(0)
        for chat in self.store.config.monitor_chats:
            self.append_row(
                self.monitor_table,
                [
                    chat.chat_id,
                    chat.threshold,
                    chat.account,
                    chat.source_chat_id,
                    str(chat.add_count),
                    str(chat.current_count),
                    chat.last_check,
                    chat.last_topup,
                ],
            )

    def append_row(self, table: QTableWidget, values: list[str]):
        row = table.rowCount()
        table.insertRow(row)
        for column, value in enumerate(values):
            table.setItem(row, column, QTableWidgetItem(value))

    def add_account_row(self):
        self.append_row(self.accounts_table, ["account", "", "не проверен", ""])

    def delete_account_row(self):
        self.remove_selected_row(self.accounts_table)

    def add_proxy_row(self):
        self.append_row(self.proxies_table, ["http://127.0.0.1:8080/", "http", "не проверен"])

    def delete_proxy_row(self):
        self.remove_selected_row(self.proxies_table)

    def add_source_chat_row(self):
        self.append_row(self.source_chats_table, [self.source_chat_combo.currentText().strip()])

    def delete_source_chat_row(self):
        self.remove_selected_row(self.source_chats_table)

    def add_own_chat_row(self):
        self.append_row(
            self.own_chats_table,
            [self.my_chat_name_combo.currentText().strip(), self.own_chat_combo.currentText().strip()],
        )

    def delete_own_chat_row(self):
        self.remove_selected_row(self.own_chats_table)

    def add_monitor_row(self):
        self.append_row(self.monitor_table, ["", "95%", self.store.config.active_account, "", "100", "0", "", ""])

    def delete_monitor_row(self):
        self.remove_selected_row(self.monitor_table)

    def remove_selected_row(self, table: QTableWidget):
        row = table.currentRow()
        if row >= 0:
            table.removeRow(row)

    def table_value(self, table: QTableWidget, row: int, column: int) -> str:
        item = table.item(row, column)
        return item.text().strip() if item else ""

    def unique_sources_from_table(self) -> list[SourceChat]:
        values = []
        seen = set()
        for row in range(self.source_chats_table.rowCount()):
            chat_id = self.table_value(self.source_chats_table, row, 0)
            if chat_id and chat_id not in seen:
                values.append(SourceChat(chat_id))
                seen.add(chat_id)
        current = self.source_chat_combo.currentText().strip()
        if current and current not in seen:
            values.append(SourceChat(current))
        return values

    def unique_own_chats_from_table(self) -> list[OwnChat]:
        values = []
        seen_ids = set()
        for row in range(self.own_chats_table.rowCount()):
            name = self.table_value(self.own_chats_table, row, 0)
            chat_id = self.table_value(self.own_chats_table, row, 1)
            if chat_id and chat_id not in seen_ids:
                values.append(OwnChat(name, chat_id))
                seen_ids.add(chat_id)
        current_name = self.my_chat_name_combo.currentText().strip()
        current_id = self.own_chat_combo.currentText().strip()
        if current_id and current_id not in seen_ids:
            values.append(OwnChat(current_name, current_id))
        return values

    def save_from_tables(self):
        accounts = []
        for row in range(self.accounts_table.rowCount()):
            accounts.append(
                Account(
                    name=self.table_value(self.accounts_table, row, 0) or "default",
                    phone=self.table_value(self.accounts_table, row, 1),
                    status=self.table_value(self.accounts_table, row, 2),
                    proxy=self.table_value(self.accounts_table, row, 3),
                )
            )
        proxies = []
        for row in range(self.proxies_table.rowCount()):
            proxies.append(
                Proxy(
                    address=self.table_value(self.proxies_table, row, 0),
                    proxy_type=self.table_value(self.proxies_table, row, 1) or "http",
                    status=self.table_value(self.proxies_table, row, 2),
                )
            )
        monitor_chats = []
        for row in range(self.monitor_table.rowCount()):
            monitor_chats.append(
                MonitorChat(
                    chat_id=self.table_value(self.monitor_table, row, 0),
                    threshold=self.table_value(self.monitor_table, row, 1) or "95%",
                    account=self.table_value(self.monitor_table, row, 2) or self.store.config.active_account,
                    source_chat_id=self.table_value(self.monitor_table, row, 3),
                    add_count=int(self.table_value(self.monitor_table, row, 4) or "100"),
                    current_count=int(self.table_value(self.monitor_table, row, 5) or "0"),
                    last_check=self.table_value(self.monitor_table, row, 6),
                    last_topup=self.table_value(self.monitor_table, row, 7),
                )
            )

        self.store.config.accounts = accounts or [Account()]
        self.store.config.proxies = proxies
        self.store.config.source_chats = self.unique_sources_from_table()
        self.store.config.own_chats = self.unique_own_chats_from_table()
        self.store.config.monitor_chats = monitor_chats
        self.store.config.active_account = self.account_combo.currentText().strip() or self.store.config.active_account
        self.store.config.selected_source_chat_id = self.source_chat_combo.currentText().strip()
        self.store.config.selected_own_chat_id = self.own_chat_combo.currentText().strip()
        self.store.config.selected_own_chat_name = self.my_chat_name_combo.currentText().strip()
        self.store.config.auto_mode_enabled = self.auto_mode_checkbox.isChecked()
        self.store.config.rotate_accounts_enabled = self.rotate_accounts_checkbox.isChecked()
        self.store.config.schedule_enabled = self.schedule_checkbox.isChecked()
        self.store.config.schedule_times = self.schedule_times_input.text().strip()
        self.store.config.schedule_runs_per_time = self.schedule_runs_spin.value()
        self.store.config.auto_topup_enabled = self.auto_topup_checkbox.isChecked()
        self.store.config.check_interval_minutes = self.interval_spin.value()
        self.store.config.language = self.language_combo.currentText()
        self.store.config.sounds_enabled = self.sounds_checkbox.isChecked()
        self.store.save()
        self.sync_timer()
        self.refresh_quick_controls()
        self.log_line("💾 Настройки сохранены")

    def save_quick_settings(self):
        self.save_from_tables()

    def refresh_quick_controls(self):
        self._syncing_chat_fields = True
        try:
            self.account_combo.clear()
            for account in self.store.config.accounts:
                self.account_combo.addItem(account.name)
            active = self.store.config.active_account
            if active:
                self.account_combo.setCurrentText(active)

            self.source_chat_combo.clear()
            for source in self.store.config.source_chats:
                self.source_chat_combo.addItem(source.chat_id)
            if self.store.config.selected_source_chat_id:
                self.source_chat_combo.setCurrentText(self.store.config.selected_source_chat_id)

            self.my_chat_name_combo.clear()
            self.own_chat_combo.clear()
            for chat in self.store.config.own_chats:
                self.my_chat_name_combo.addItem(chat.name or chat.chat_id)
                self.own_chat_combo.addItem(chat.chat_id)
            if self.store.config.selected_own_chat_name:
                self.my_chat_name_combo.setCurrentText(self.store.config.selected_own_chat_name)
            if self.store.config.selected_own_chat_id:
                self.own_chat_combo.setCurrentText(self.store.config.selected_own_chat_id)
        finally:
            self._syncing_chat_fields = False

    def on_source_changed(self, value: str):
        if self._syncing_chat_fields:
            return
        self.store.config.selected_source_chat_id = value.strip()

    def on_own_name_changed(self, value: str):
        if self._syncing_chat_fields:
            return
        chat = next((item for item in self.store.config.own_chats if item.name == value.strip()), None)
        if chat:
            self._syncing_chat_fields = True
            self.own_chat_combo.setCurrentText(chat.chat_id)
            self._syncing_chat_fields = False

    def on_own_id_changed(self, value: str):
        if self._syncing_chat_fields:
            return
        chat = next((item for item in self.store.config.own_chats if item.chat_id == value.strip()), None)
        if chat:
            self._syncing_chat_fields = True
            self.my_chat_name_combo.setCurrentText(chat.name)
            self._syncing_chat_fields = False

    def set_active_account(self):
        row = self.accounts_table.currentRow()
        if row < 0:
            return
        self.store.config.active_account = self.table_value(self.accounts_table, row, 0) or "default"
        self.save_from_tables()
        self.log_line(f"👤 Активный аккаунт: {self.store.config.active_account}")

    def close_sessions(self):
        if self.worker and self.worker.isRunning():
            QMessageBox.warning(self, "Сессии", "Сначала остановите текущую операцию.")
            return
        if SESSIONS_DIR.exists():
            shutil.rmtree(SESSIONS_DIR)
        self.log_line("🔒 Все локальные сессии закрыты")

    def log_panel_clear(self):
        self.log_panel.clear()

    def log_line(self, message: str):
        self.log_panel.append(message)

    def selected_account(self) -> Account:
        self.save_from_tables()
        name = self.account_combo.currentText().strip() or self.store.config.active_account
        for account in self.store.config.accounts:
            if account.name == name:
                self.store.config.active_account = name
                self.store.save()
                return account
        return self.store.config.accounts[0]

    def active_proxy(self, account: Account) -> Optional[Proxy]:
        for proxy in self.store.config.proxies:
            if proxy.address and proxy.address == account.proxy:
                return proxy
        return None

    def start_worker(self, action: str, payload: dict[str, Any]):
        if self.worker and self.worker.isRunning():
            QMessageBox.warning(self, "Операция уже выполняется", "Сначала нажмите «Стоп» или дождитесь завершения.")
            return
        account = self.selected_account()
        proxy = self.active_proxy(account)
        self.worker = BrowserWorker(action, account, proxy, payload, self)
        self.worker.log.connect(self.log_line)
        self.worker.finished_ok.connect(self.on_worker_done)
        self.worker.failed.connect(self.on_worker_failed)
        self.worker.start()
        self.log_line(f"▶ Запуск операции: {action}")

    def start_add(self):
        chat_id = self.source_chat_combo.currentText().strip()
        if not chat_id:
            QMessageBox.warning(self, "ID", "Укажите ID чужого чата.")
            return
        self.save_quick_settings()
        self.start_worker(
            "add",
            {
                "target_chat_id": chat_id,
                "max_additions": self.add_limit.value(),
                "my_chat_name": self.my_chat_name_combo.currentText().strip() or add_contacts.MY_CHAT_NAME,
            },
        )

    def start_invite(self):
        chat_id = self.own_chat_combo.currentText().strip()
        if not chat_id:
            QMessageBox.warning(self, "ID", "Укажите ID своего чата.")
            return
        self.save_quick_settings()
        self.start_worker("invite", {"chat_id": chat_id, "max_invites": self.invite_limit.value()})

    def start_delete(self):
        self.save_quick_settings()
        self.start_worker("delete", {"max_deletions": self.delete_limit.value()})

    def start_auto(self):
        self.save_quick_settings()
        if not self.store.config.source_chats:
            QMessageBox.warning(self, "Авто-режим", "Добавьте хотя бы один ID чужого чата.")
            return
        if not self.store.config.own_chats:
            QMessageBox.warning(self, "Авто-режим", "Добавьте хотя бы один ваш чат: название + ID.")
            return
        self.start_worker(
            "auto",
            {
                "source_chats": [asdict(item) for item in self.store.config.source_chats],
                "own_chats": [asdict(item) for item in self.store.config.own_chats],
                "accounts": [asdict(item) for item in self.store.config.accounts],
                "rotate_accounts": self.rotate_accounts_checkbox.isChecked(),
                "add_limit": self.add_limit.value(),
                "invite_limit": self.invite_limit.value(),
                "delete_limit": self.delete_limit.value(),
            },
        )

    def stop_worker(self):
        if self.worker and self.worker.isRunning():
            self.worker.stop()
            self.log_line("⏹ Остановка запрошена")

    def on_worker_done(self, message: str):
        self.log_line(f"✅ {message}")
        self.worker = None

    def on_worker_failed(self, message: str):
        self.log_line(f"❌ Ошибка:\n{message}")
        self.worker = None

    def sync_timer(self):
        if self.store.config.auto_topup_enabled:
            self.monitor_timer.start(self.store.config.check_interval_minutes * 60 * 1000)
        else:
            self.monitor_timer.stop()

    def parse_schedule_times(self) -> list[str]:
        values = []
        for chunk in self.schedule_times_input.text().replace(";", ",").split(","):
            value = chunk.strip()
            if not value:
                continue
            try:
                parsed = datetime.strptime(value, "%H:%M")
                values.append(parsed.strftime("%H:%M"))
            except ValueError:
                self.log_line(f"⚠️ Неверное время в расписании: {value}")
        return values

    def check_schedule(self):
        if not self.schedule_checkbox.isChecked():
            return
        if self.worker and self.worker.isRunning():
            return
        times = self.parse_schedule_times()
        now = datetime.now()
        current = now.strftime("%H:%M")
        if current not in times:
            return
        key = now.strftime("%Y-%m-%d") + " " + current
        history = self.store.config.schedule_run_history
        done = int(history.get(key, 0))
        if done >= self.schedule_runs_spin.value():
            return
        history[key] = done + 1
        self.store.config.schedule_run_history = history
        self.store.save()
        self.log_line(f"⏰ Расписание: запуск {history[key]}/{self.schedule_runs_spin.value()} на {current}")
        if self.auto_mode_checkbox.isChecked():
            self.start_auto()
        else:
            self.start_invite()

    def threshold_reached(self, current: int, threshold: str, reference_max: int) -> bool:
        threshold = threshold.strip()
        if threshold.endswith("%"):
            percent = float(threshold.rstrip("%")) / 100
            base = reference_max or current
            return current < int(base * percent)
        return current < int(threshold)

    def refresh_monitoring(self):
        self.save_from_tables()
        for chat in self.store.config.monitor_chats:
            if not chat.chat_id:
                continue
            if self.threshold_reached(chat.current_count, chat.threshold, chat.reference_max):
                if not chat.source_chat_id:
                    self.log_line(f"⚠️ Для чата {chat.chat_id} не указан источник")
                    continue
                self.start_worker(
                    "topup",
                    {
                        "chat_id": chat.chat_id,
                        "source_chat_id": chat.source_chat_id,
                        "add_count": chat.add_count,
                        "my_chat_name": self.my_chat_name_combo.currentText().strip() or add_contacts.MY_CHAT_NAME,
                    },
                )
                return
            self.start_worker("count", {"chat_id": chat.chat_id})
            return
        self.log_line("— Нет чатов для мониторинга")


def main():
    from PyQt6.QtCore import QLoggingCategory

    QLoggingCategory.setFilterRules("qt.gui.image.*=false\nqt.widgets.graphicseffect*=false")
    app = QApplication(sys.argv)
    app.setApplicationName("Max Auto Tool")
    window = MainWindow()
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
