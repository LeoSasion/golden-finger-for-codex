"""Focused onboarding and practice views using the incumbent native styles."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox

from relay_diagnostics import connection_steps
from relay_experience import CHAT_TEST_PROMPT, PracticeSession, repair_prompt
from relay_preferences import save_preferences
from relay_protocol import RelayError


class ExperienceUI:
    COMPACT_WIDTH = 360
    COMPACT_IDLE_HEIGHT = 52
    COMPACT_STAGE = 170

    def _build_experience_controls(self) -> None:
        self._selection_lock_id = None
        self._queue_expanded = False
        self._had_pending_requests = False
        self._experience_windows = {}
        self._full_geometry = None
        self._compact_mode = self._window_preferences.get("compact_mode", False)
        self._timer_expanded = False
        self._decision_mode = "empty"
        self.compact_timer_button = ttk.Button(
            self.header, command=self._toggle_compact_timer, style="Diag.HAR.TButton",
            padding=(5, 1),
        )
        if self._compact_mode:
            self._enter_compact_window()
        self.mode_button = ttk.Button(self.preferences_row, text="紧凑模式",
                                      command=self.toggle_compact_mode, style="Diag.HAR.TButton")
        self.mode_button.grid(row=0, column=5, padx=(8, 0))
        self.queue_button = ttk.Button(self.preferences_row, text="查看队列",
                                       command=self.show_request_queue, style="Diag.HAR.TButton")
        self.queue_button.grid(row=0, column=6, padx=(8, 0))
        self._has_options = False
        self.other_option_button = ttk.Button(
            self.decision_panel, command=self.show_other_options, cursor="hand2",
        )
        self.other_option_button.bind("<ButtonPress-1>", lambda _: self._note_decision_interaction())
        self.tree.bind("<ButtonRelease-1>", self._lock_user_selection, add="+")
        self.tree.bind("<KeyRelease>", self._lock_user_selection, add="+")
        self.root.bind("<F1>", lambda _event: self.show_connection_guide())
        self.root.bind("<F2>", lambda _event: self.toggle_compact_mode())
        self.root.bind("<F3>", lambda _event: self.show_practice())

    def _note_decision_interaction(self) -> None:
        self._reset_auto_approve_timers()
        self._lock_current_request()

    def _lock_current_request(self) -> None:
        if self.current_request_id and self._request_rows.get(self.current_request_id, {}).get("state") == "pending":
            self._selection_lock_id = self.current_request_id

    def _lock_user_selection(self, _event=None) -> None:
        selection = self.tree.selection()
        if selection:
            item = str(selection[0])
            if item.startswith("request:"):
                self._selection_lock_id = item.removeprefix("request:")

    def _selection_is_protected(self) -> bool:
        return bool(self.current_request_id and (
            self._selection_lock_id == self.current_request_id
            or self._detail_expanded
            or self.root.focus_get() is self.other_option_button
            or self.other_option_button.instate(["pressed"])
            or any(button._pressed or button._native_invoke_pending or (button._enabled and button._focused)
                   for button in (self.approve_button, self.reject_button, self.stop_button))))

    def _refresh_experience(self, pending_count: int) -> None:
        if self._request_rows.get(self._selection_lock_id, {}).get("state") != "pending":
            self._selection_lock_id = None
        if self._compact_mode:
            label = "收起" if self._queue_expanded else "队列"
            wait = self._auto_approve_wait_seconds
            timer = f"自动 {wait} 秒" if wait else "手动确认"
            if self._auto_approval_editing or self._detail_expanded or self._auto_approval_modal_depth:
                timer = "已暂停" if wait or self._auto_approval_editing else timer
            self.compact_timer_button.configure(text=timer + (" ▴" if self._timer_expanded else " ▾"))
        else:
            label = "查看队列"
        self.queue_button.configure(text=f"{label} {pending_count}" if pending_count else label)
        self.mode_button.configure(text="完整视图" if self._compact_mode else "紧凑模式")

    def _enter_compact_window(self) -> None:
        # A short requested height lets Tk follow the current card's measured minimum.
        self._compact_restore = None
        self.root.minsize(self.COMPACT_WIDTH, self.COMPACT_IDLE_HEIGHT)
        self.root.geometry(f"{self.COMPACT_WIDTH}x{self.COMPACT_IDLE_HEIGHT}")

    def _toggle_compact_timer(self) -> None:
        self._timer_expanded = not self._timer_expanded
        self._apply_responsive_layout(force=True)
        self._refresh_experience(self.store.active_counts()[0])
        if self._timer_expanded:
            self.auto_approve_wait_input.focus_set()
        else:
            self.compact_timer_button.focus_set()

    @property
    def _compact_layout(self) -> bool:
        return self._compact_mode and not self._queue_expanded

    def _apply_experience_layout(self) -> None:
        small = self._compact_mode
        if small or self.root.winfo_width() < 820:
            self.sound_toggle.grid_remove()
        else:
            self.sound_toggle.grid()
        self.header.configure(padding=(6, 1) if small else (16, 12))
        self.main.configure(padding=(2, 0, 2, 2) if small else (16, 0, 16, 0))
        for button in (self.computer_use_guidance_button, self.mode_button, self.queue_button):
            button.configure(padding=(5, 1) if small else (10, 7))
            button.grid_configure(padx=(4 if small else 8, 0))
        for widget in (self.brand_mark, self.brand_title, self.diagnostics_button, self.footer,
                       self.restart_panel, self.inventory_label, self.status_label):
            if small:
                widget.grid_remove()
            else:
                widget.grid()
        self.tree.configure(height=3 if small else 8)
        self.task_panel.configure(padding=(10, 6) if small else (16, 14, 16, 16))
        if self._compact_layout:
            self.task_panel.grid_remove()
        elif small:
            self.task_panel.grid(row=1, column=0, columnspan=2, padx=0, pady=(6, 0))
        else:
            self.task_panel.grid(row=0, column=0, columnspan=1, padx=(0, 6), pady=0)
        if small:
            self.header_subtitle.configure(text="管理员" if self.store.elevated else "普通权限")
            self.header_subtitle.grid_configure(row=0, column=0, sticky="w")
            self.compact_timer_button.grid(row=0, column=1, sticky="w", padx=(6, 0))
            self.main.columnconfigure(0, weight=1, minsize=0, uniform="")
            self.main.columnconfigure(1, weight=0, minsize=0, uniform="")
            self.decision_panel.grid_configure(column=0, columnspan=2, padx=0)
            self.source_label.grid_configure(in_=self.decision_header, row=0, column=1,
                                             padx=(6, 0), pady=0, sticky="w")
            self._summary_signature = None
        else:
            self.compact_timer_button.grid_remove()
            self.header_subtitle.configure(text=self.permission_text)
            self.header_subtitle.grid_configure(row=1, column=1, sticky="nw")
            self.decision_panel.grid_configure(column=1, columnspan=1, padx=(6, 0))
            self.source_label.grid_configure(in_=self.decision_panel, row=1, column=0,
                                             padx=0, pady=(6, 0), sticky="ew")
        if small and not self._timer_expanded:
            self.timer_panel.grid_remove()
        else:
            self.timer_panel.configure(padding=(8, 5) if small else (14, 8))
            self.timer_panel.grid(pady=(5 if small else 12, 0))
            self.auto_approve_status.grid_configure(
                row=1 if small else 0, column=0 if small else 4, columnspan=5 if small else 1,
                padx=0 if small else (12, 0), pady=(3 if small else 0, 0),
            )

    def toggle_compact_mode(self) -> None:
        values = {**self._window_preferences, "compact_mode": not self._compact_mode}
        try:
            save_preferences(self._window_preferences_path, values)
        except OSError:
            self._show_modal_message(messagebox.showerror, "无法保存视图", "请检查偏好目录的写入权限。", parent=self.root)
            return
        if not self._compact_mode:
            self._full_geometry = self.root.geometry()
        self._queue_expanded = False
        self._compact_mode = values["compact_mode"]
        self._window_preferences = values
        if self._compact_mode:
            self._timer_expanded = False
            self._enter_compact_window()
        else:
            self.root.geometry(self._full_geometry or "980x720")
        self._apply_responsive_layout(force=True)
        self._refresh_experience(self.store.active_counts()[0])
        if self.current_request_id:
            self._render_detail(self.current_request_id)
        elif self._decision_mode == "empty":
            self._render_empty_state()

    def show_request_queue(self) -> None:
        if self._compact_mode:
            self._queue_expanded = not self._queue_expanded
            self._apply_responsive_layout(force=True)
            self._refresh_experience(self.store.active_counts()[0])
            if self._compact_layout:
                self.queue_button.focus_set()
                return
        self.tree.focus_set()
        pending = next((item for item in self._request_rows.values() if item["state"] == "pending"), None)
        if pending and self.tree.exists(self._request_item_id(pending["request_id"])):
            self.tree.see(self._request_item_id(pending["request_id"]))

    def show_other_options(self) -> None:
        request_id = self.current_request_id
        if not request_id:
            return
        try:
            detail = self.store.detail_for_gui(request_id)
        except RelayError:
            return
        frozen = detail["frozen"]
        options = frozen.get("options", [])
        if detail["state"] != "pending" or frozen.get("decision_type") != "single_select" or len(options) < 2:
            return
        self._lock_current_request()
        window = self._experience_window("options", "选择答案")
        if window is None:
            return
        small = self._compact_mode
        if small:
            window.minsize(self.COMPACT_WIDTH, 240)
            window.geometry(f"{self.COMPACT_WIDTH}x{min(410, 162 + len(options) * 65)}")
        panel, footer = self._experience_body(window, padding=10 if small else 20)
        ttk.Label(panel, text=frozen["exact_action"], style="DialogHeading.HAR.TLabel" if small else "Title.HAR.TLabel",
                  wraplength=540, justify=tk.LEFT).pack(fill=tk.X)
        ttk.Label(panel, text="选择一项，点击「提交答案」后才会发送。", style="Meta.HAR.TLabel").pack(
            anchor=tk.W, pady=(4, 8 if small else 18))
        selected = tk.StringVar(window)
        radios = []
        for index, option in enumerate(options, 1):
            label = f"{index}.  {option['label']}"
            if option["recommended"] and "推荐" not in option["label"]:
                label += "  （推荐）"
            if option.get("description"):
                label += "\n" + option["description"]
            radio = tk.Radiobutton(
                panel, text=label, variable=selected, value=option["id"], anchor=tk.W,
                justify=tk.LEFT, wraplength=480, padx=8 if small else 12, pady=6 if small else 12,
                font=self.style.lookup("HAR.TLabel", "font") if small else ("Microsoft YaHei UI", 11),
                relief=tk.FLAT, borderwidth=0, highlightthickness=2, cursor="hand2",
            )
            radio.pack(fill=tk.X, pady=(0, 8))
            radios.append(radio)

        status = ttk.Label(footer, text="尚未选择", style="Meta.HAR.TLabel", wraplength=330 if small else 470)
        status.pack(anchor=tk.W, pady=(0, 8))
        actions = ttk.Frame(footer, style="HAR.TFrame")
        actions.pack(fill=tk.X)
        def submit() -> None:
            try:
                self.store.select_option_from_gui(request_id, selected.get())
            except RelayError as exc:
                status.configure(text=exc.message)
                submit_button.state(["disabled"])
                for radio in radios:
                    radio.configure(state=tk.DISABLED)
                back_button.focus_set()
                return
            window.destroy()
            if self.current_request_id == request_id:
                self._render_detail(request_id)
            self.detail_toggle_button.focus_set()

        submit_button = ttk.Button(actions, text="提交答案", command=submit, style="Primary.HAR.TButton")
        submit_button.state(["disabled"])
        submit_button.pack(side=tk.LEFT)

        def go_back(_event=None) -> str:
            window.destroy()
            self.other_option_button.focus_set()
            return "break"

        back_button = ttk.Button(actions, text="返回卡片", command=go_back, style="Diag.HAR.TButton")
        back_button.pack(side=tk.LEFT, padx=8)
        def paint_options(_event=None):
            p = self.palette
            for radio in radios:
                chosen = radio.cget("value") == selected.get()
                radio.configure(background=p.tint if chosen else p.surface, foreground=p.text,
                                activebackground=p.tint if chosen else p.secondary_hover,
                                activeforeground=p.text, selectcolor=p.gold if chosen else p.surface, highlightcolor=p.accent,
                                highlightbackground=p.gold if chosen else p.border)

        def selection_changed(*_args):
            paint_options()
            index = next(i for i, opt in enumerate(options, 1) if opt["id"] == selected.get())
            status.configure(text=f"已选第 {index} 项，尚未提交")
            submit_button.state(["!disabled"])

        paint_options()
        selected.trace_add("write", selection_changed)
        window.bind("<<RelayTheme>>", paint_options, add="+")
        window.protocol("WM_DELETE_WINDOW", go_back)
        window.bind("<Escape>", go_back)
        if self.root.state() != "withdrawn":
            def focus_options(event):
                if event.widget is window:
                    window.unbind("<Map>")
                    window.grab_set()
                    radios[0].focus_set()
            window.bind("<Map>", focus_options)

    def _copy_experience_text(self, text: str, status=None) -> None:
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update_idletasks()
        except tk.TclError:
            if status is not None:
                status.configure(text="复制失败，请重试。")
            return
        if status is not None:
            status.configure(text="已复制，请粘贴到目标聊天。")

    def _experience_window(self, key: str, title: str):
        existing = self._experience_windows.get(key)
        if existing is not None and existing.winfo_exists():
            if self.root.state() != "withdrawn":
                existing.lift()
            return None
        window = tk.Toplevel(self.root)
        window.title(title)
        window.transient(self.root)
        window.geometry("620x530")
        window.configure(background=self.palette.window)
        window.minsize(540, 480)
        if self.root.state() == "withdrawn":
            window.withdraw()
        self._experience_windows[key] = window
        self._auto_approval_modal_depth += 1
        self._reset_auto_approve_timers()
        def destroyed(event):
            if event.widget is window:
                self._experience_windows.pop(key, None)
                self._auto_approval_modal_depth = max(0, self._auto_approval_modal_depth - 1)
                self._reset_auto_approve_timers()
        window.bind("<Destroy>", destroyed, add="+")
        window.protocol("WM_DELETE_WINDOW", window.destroy)
        window.bind("<Escape>", lambda _event: window.destroy())
        return window

    def _experience_body(self, window, *, padding=20):
        outer = ttk.Frame(window, padding=padding, style="HAR.TFrame")
        outer.pack(fill=tk.BOTH, expand=True)
        footer = ttk.Frame(outer, style="HAR.TFrame")
        footer.pack(side=tk.BOTTOM, fill=tk.X, pady=(10, 0))
        def fit_actions(event):
            for row in footer.winfo_children():
                children = row.winfo_children()
                stack = sum(item.winfo_reqwidth() + 12 for item in children) > event.width
                for child in children:
                    if child.winfo_manager() == "pack":
                        child.pack_configure(side=tk.TOP if stack else tk.LEFT,
                                             anchor=tk.W, padx=(0, 8), pady=2)
        footer.bind("<Configure>", fit_actions)
        viewport = ttk.Frame(outer, style="HAR.TFrame")
        viewport.pack(fill=tk.BOTH, expand=True)
        canvas = tk.Canvas(viewport, highlightthickness=0, borderwidth=0,
                           background=self.palette.window)
        scrollbar = ttk.Scrollbar(viewport, orient=tk.VERTICAL, command=canvas.yview,
                                   style="HAR.Vertical.TScrollbar")
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        def fit_scrollbar(first, last):
            scrollbar.set(first, last)
            if float(first) > 0 or float(last) < 1:
                if not scrollbar.winfo_manager():
                    scrollbar.pack(side=tk.RIGHT, fill=tk.Y, before=canvas)
            elif scrollbar.winfo_manager():
                scrollbar.pack_forget()

        canvas.configure(yscrollcommand=fit_scrollbar)
        window.bind("<<RelayTheme>>", lambda _: canvas.configure(background=self.palette.window), add="+")
        body = ttk.Frame(canvas, style="HAR.TFrame")
        item = canvas.create_window(0, 0, window=body, anchor=tk.NW)
        body.bind("<Configure>", lambda _event: canvas.configure(scrollregion=canvas.bbox("all")))
        def resize(event):
            canvas.itemconfigure(item, width=event.width)
            for child in body.winfo_children():
                if isinstance(child, (ttk.Label, tk.Radiobutton)):
                    padding = 64 if isinstance(child, tk.Radiobutton) else 12
                    child.configure(wraplength=max(180, event.width - padding))
        canvas.bind("<Configure>", resize)
        def scroll(event):
            canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")
            return "break"
        window.bind("<MouseWheel>", scroll)
        window.bind("<Next>", lambda _event: canvas.yview_scroll(1, "pages"))
        window.bind("<Prior>", lambda _event: canvas.yview_scroll(-1, "pages"))
        def reveal_focus(event):
            widget = event.widget
            if widget.master is body and (bounds := canvas.bbox(item)) and bounds[3] > 0:
                top = widget.winfo_y()
                bottom = top + widget.winfo_height()
                visible_top = canvas.canvasy(0)
                height = canvas.winfo_height()
                if top < visible_top or bottom > visible_top + height:
                    offset = max(0, min(top, bottom - height))
                    canvas.yview_moveto(offset / bounds[3])
        window.bind("<FocusIn>", reveal_focus, add="+")
        return body, footer

    def show_connection_guide(self) -> None:
        window = self._experience_window("guide", "接入检查 · 跑通第一次问询")
        if window is None:
            return
        panel, footer = self._experience_body(window)
        ttk.Label(panel, text="接入检查", style="Title.HAR.TLabel").pack(anchor=tk.W)
        ttk.Label(panel, text="检查本机连接后，在要使用的聊天里发一次测试问询。", style="Meta.HAR.TLabel",
                  wraplength=540).pack(anchor=tk.W, pady=(4, 14))
        rows = []
        for _ in range(4):
            heading = ttk.Label(panel, style="DialogHeading.HAR.TLabel", wraplength=540)
            heading.pack(anchor=tk.W, pady=(8, 2))
            detail = ttk.Label(panel, style="Meta.HAR.TLabel", wraplength=540, justify=tk.LEFT)
            detail.pack(anchor=tk.W)
            rows.append((heading, detail))
        status = ttk.Label(panel, text="", style="Meta.HAR.TLabel", wraplength=540)
        status.pack(anchor=tk.W, pady=(14, 0))
        snapshot = {}
        def refresh():
            snapshot.clear()
            snapshot.update(self._diagnostic_snapshot())
            for index, ((name, state, hint), (heading, detail)) in enumerate(zip(connection_steps(snapshot), rows), 1):
                heading.configure(text=f"{index:02}    {name}   ·   {state}")
                detail.configure(text=hint)
        actions = ttk.Frame(footer, style="HAR.TFrame")
        actions.pack(fill=tk.X)
        test_button = ttk.Button(actions, text="复制聊天测试提示词", style="Primary.HAR.TButton",
                                 command=lambda: self._copy_experience_text(CHAT_TEST_PROMPT, status))
        test_button.pack(side=tk.LEFT)
        ttk.Button(actions, text="复制修复任务", style="Diag.HAR.TButton",
                   command=lambda: self._copy_experience_text(repair_prompt(snapshot), status)).pack(side=tk.LEFT, padx=6)
        ttk.Button(actions, text="刷新", style="Diag.HAR.TButton", command=refresh).pack(side=tk.RIGHT)
        links = ttk.Frame(footer, style="HAR.TFrame")
        links.pack(fill=tk.X, pady=(10, 0))
        ttk.Button(links, text="先体验演示", style="Diag.HAR.TButton", command=self.show_practice).pack(side=tk.LEFT)
        ttk.Button(links, text="详细诊断", style="Diag.HAR.TButton", command=self.show_diagnostics).pack(side=tk.LEFT, padx=6)
        window.bind("<Control-c>", lambda _event: self._copy_experience_text(CHAT_TEST_PROMPT, status))
        window.bind("<F5>", lambda _event: refresh())
        if self.root.state() != "withdrawn":
            test_button.focus_set()
        refresh()

    def show_practice(self) -> None:
        window = self._experience_window("practice", "演示模式 · 不连接真实聊天")
        if window is None:
            return
        session = PracticeSession()
        panel, footer = self._experience_body(window)
        title = ttk.Label(panel, style="Title.HAR.TLabel", wraplength=540)
        title.pack(anchor=tk.W)
        ttk.Label(panel, text="这里不会运行命令、修改偏好或生成真实授权；演示不代表聊天已经接入。",
                  style="Meta.HAR.TLabel", wraplength=540).pack(anchor=tk.W, pady=(6, 22))
        question = ttk.Label(panel, style="DialogHeading.HAR.TLabel", wraplength=540)
        question.pack(anchor=tk.W)
        choices = ttk.Label(panel, style="HAR.TLabel", wraplength=540, justify=tk.LEFT)
        choices.pack(anchor=tk.W, pady=12)
        result = ttk.Label(panel, style="DialogHeading.HAR.TLabel", wraplength=540)
        result.pack(anchor=tk.W, pady=14)
        actions = ttk.Frame(panel, style="HAR.TFrame")
        actions.pack(anchor=tk.W, pady=12)
        next_button = ttk.Button(footer, text="下一题", style="Diag.HAR.TButton", state=tk.DISABLED)
        next_button.pack(anchor=tk.W, pady=10)
        def render():
            title.configure(text=session.current["title"])
            question.configure(text=session.current["question"])
            choices.configure(text="\n".join(f"{index}. {label}" for index, label in enumerate(session.current["choices"], 1)))
            result.configure(text="请试着选择同意、拒绝或停止。")
            next_button.configure(state=tk.DISABLED)
        def answer(action):
            result.configure(text=session.answer(action))
            next_button.configure(state=tk.NORMAL)
        for label, action in (("同意", "agree"), ("拒绝", "reject"), ("停止", "stop")):
            button = ttk.Button(actions, text=label, style="Diag.HAR.TButton", command=lambda value=action: answer(value))
            button.pack(side=tk.LEFT, padx=(0, 12))
            if action == "agree" and self.root.state() != "withdrawn":
                button.focus_set()
        def advance():
            if session.advance():
                render()
            else:
                title.configure(text="演示完成 · 再跑通真实聊天")
                question.configure(text="将测试提示词发给 Agent，真实回执才能证明该聊天已接入。")
                choices.configure(text="")
                actions.pack_forget()
                next_button.configure(text="复制聊天测试提示词", command=lambda: self._copy_experience_text(CHAT_TEST_PROMPT, result))
        next_button.configure(command=advance)
        render()
