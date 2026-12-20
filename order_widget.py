# -*- coding: utf-8 -*-
"""결제용 PC 위젯 — «품의결제 AI 에이전트 운영중» 표시 + 오늘 현황 + 결제 담당자가 고치는 설정.

  .\\.venv\\Scripts\\python.exe -X utf8 order_widget.py          띄운다 (항상 맨 위, 작은 창)
  .\\.venv\\Scripts\\python.exe -X utf8 order_widget.py --shot 경로.png   창을 그려 PNG 로 저장하고 끝낸다 (시험용)

보이는 것: 운영 상태(운영중/일시정지) · 오늘 승인 건수·합계 · 접수함 대기 건수(1분마다, 접수함 연결이 안 되어 있으면 «—»)
고칠 수 있는 것: 결제 담당자 · 건당 상한 · 하루 합계 상한 · 하루 건수 상한 · 확인코드 유효 시간 · 금액 되묻기 · 일시정지
  → [저장] 을 누르면 order_guard.json 에 바로 반영된다 (다음 «진행» 검사부터 새 값). 카드·비밀번호는 여기에 없다.
"""
import re
import sys
import threading
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

import order_guard

GREEN, AMBER, INK, MUTED, BG = "#17615b", "#8a4f00", "#1e3133", "#4d6265", "#f3f6f3"      # AMBER: 배경 위 글자 대비 4.5:1 이상
FIELDS = [("approver", "결제 담당자 (쿨메신저 표시 이름)", str),
          ("max_amount_per_order", "건당 상한 (원)", int),
          ("max_amount_per_day", "하루 합계 상한 (원)", int),
          ("max_orders_per_day", "하루 건수 상한 (건)", int),
          ("code_ttl_minutes", "확인코드 유효 시간 (분)", int)]


def _pending_counts():
    """접수함 대기 건수 {상태: 건수} — 연결이 없거나 실패하면 None"""
    try:
        import order_collect
        out = {}
        for x in order_collect.call(action="list")["list"]:
            out[x["status"]] = out.get(x["status"], 0) + 1
        return out
    except BaseException:
        return None


def _pending_counts_raw():
    """{접수번호: 상태} (열린 건만) — 연결이 없으면 None"""
    try:
        import order_collect
        return {x["no"]: x["status"] for x in order_collect.call(action="list")["list"]}
    except BaseException:
        return None


class Widget:
    def __init__(self, root):
        self.root = root
        root.title("품의결제 AI 에이전트")
        root.configure(bg=BG)
        root.attributes("-topmost", True)
        root.resizable(False, True)
        f = ("Malgun Gothic", 10)
        outer = tk.Frame(root, bg=BG)
        outer.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(outer, bg=BG, highlightthickness=0)
        self.sbar = ttk.Scrollbar(outer, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.sbar.set)
        self.canvas.pack(side="left", fill="both", expand=True)
        body = tk.Frame(self.canvas, bg=BG)          # 모든 칸은 여기에 쌓는다 — 화면이 낮으면 스크롤된다
        self.canvas.create_window((0, 0), window=body, anchor="nw")
        body.bind("<Configure>", lambda e: self._fit())
        self.body = body
        self.status = tk.Label(body, font=("Malgun Gothic", 13, "bold"), bg=BG, anchor="w")
        self.status.pack(fill="x", padx=14, pady=(12, 0))
        self.sub = tk.Label(body, font=f, bg=BG, fg=MUTED, anchor="w")
        self.sub.pack(fill="x", padx=14)
        self.stats = tk.Label(body, font=f, bg=BG, fg=INK, anchor="w", justify="left")
        self.stats.pack(fill="x", padx=14, pady=(8, 4))
        self.queue = tk.Label(body, font=f, bg=BG, fg=INK, anchor="w", justify="left")
        self.queue.pack(fill="x", padx=14, pady=(0, 6))
        ttk.Separator(body).pack(fill="x", padx=14, pady=4)
        tk.Label(body, text="설정 (결제 담당자)", font=("Malgun Gothic", 10, "bold"), bg=BG, fg=INK, anchor="w").pack(fill="x", padx=14)
        form = tk.Frame(body, bg=BG)
        form.pack(fill="x", padx=14, pady=4)
        self.vars = {}
        for r, (k, label, _t) in enumerate(FIELDS):
            tk.Label(form, text=label, font=f, bg=BG, fg=INK, anchor="w").grid(row=r, column=0, sticky="w", pady=2)
            v = tk.StringVar()
            tk.Entry(form, textvariable=v, width=18, font=f, justify="right").grid(row=r, column=1, padx=(10, 0), pady=2)
            self.vars[k] = v
        self.retype = tk.BooleanVar()
        tk.Checkbutton(body, text="«진행» 에 금액을 다시 적게 함 (권장)", variable=self.retype, bg=BG, font=f, anchor="w").pack(fill="x", padx=12)
        self.org_only = tk.BooleanVar()
        tk.Checkbutton(body, text="접수자 이름은 쿨메신저 조직도에 있는 사람만 인정 (꺼 두면 직접 입력한 이름을 그대로 받습니다)",
                       variable=self.org_only, bg=BG, font=f, anchor="w", justify="left", wraplength=400).pack(fill="x", padx=12)
        self.paused = tk.BooleanVar()
        tk.Checkbutton(body, text="일시정지 (켜 두면 모든 «진행» 이 거절됩니다)", variable=self.paused, bg=BG, font=f, anchor="w",
                       command=self._toggle_pause).pack(fill="x", padx=12)
        ttk.Separator(body).pack(fill="x", padx=14, pady=4)
        tk.Label(body, text="결제 방식", font=("Malgun Gothic", 10, "bold"), bg=BG, fg=INK, anchor="w").pack(fill="x", padx=14)
        self.mode = tk.StringVar()
        for val, txt in (("manual", "사람이 입력 — 인증서 창까지 자동, 비밀번호·[결제진행] 은 사람이 (보안창이어도 가능)"),
                         ("web", "자동 입력 — 저장해 둔 결제 비밀번호를 넣고 [결제진행] 까지 (ISP 창이 웹 화면일 때만. 저장 안 했으면 검은 창에서 묻습니다)")):
            tk.Radiobutton(body, text=txt, value=val, variable=self.mode, bg=BG, font=f, anchor="w", justify="left",
                           wraplength=400, command=self._mode_changed).pack(fill="x", padx=12)
        self.real = tk.BooleanVar()
        tk.Checkbutton(body, text="실결제 허용 (꺼 두면 «연습» 만 됩니다)", variable=self.real, bg=BG, font=f, anchor="w",
                       command=self._real_changed).pack(fill="x", padx=12, pady=(4, 0))
        self.auto = tk.BooleanVar()
        tk.Checkbutton(body, text="자동 결제 — 담당자의 «진행» 답장이 확인되면 위젯 단추 없이 바로 결제 (기본 꺼짐)", variable=self.auto, bg=BG, font=f,
                       anchor="w", justify="left", wraplength=400, command=self._auto_changed).pack(fill="x", padx=12, pady=(2, 0))
        self.auto_note = tk.Label(body, font=f, bg=BG, fg=MUTED, anchor="w", justify="left", wraplength=400)
        self.auto_note.pack(fill="x", padx=34)
        row2 = tk.Frame(body, bg=BG)
        row2.pack(fill="x", padx=14, pady=(2, 0))
        tk.Button(row2, text="결제 비밀번호 저장…", command=self.save_secret, font=f, relief="flat", bg="#e6efe9", padx=8).pack(side="left")
        tk.Button(row2, text="지우기", command=self.forget_secret, font=f, relief="flat", padx=8).pack(side="left", padx=4)
        tk.Button(row2, text="자동 결제 감시 켜기 (검은 창)", command=self.start_autopay, font=f, relief="flat", bg="#e6efe9", padx=8).pack(side="left", padx=4)
        self.pay_btn = tk.Button(body, text="승인된 11번가 건 결제 진행 (검은 명령 창이 열립니다)", command=self.start_checkout, font=f,
                                 relief="flat", bg="#e6efe9", padx=10)
        self.pay_btn.pack(fill="x", padx=14, pady=(6, 0))
        self.pending = tk.Label(body, font=f, bg=BG, fg=MUTED, anchor="w")
        self.pending.pack(fill="x", padx=14)
        tk.Button(body, text="승인 요청 보내기 · «진행» 답장 확인 (쿨메신저)…", command=self.open_notify, font=f,
                  relief="flat", bg="#e6efe9", padx=10).pack(fill="x", padx=14, pady=(6, 0))
        tk.Button(body, text="계정·연결 설정 (접수함 · 11번가 · 옥션)…", command=self.open_accounts, font=f,
                  relief="flat", bg="#e6efe9", padx=10).pack(fill="x", padx=14, pady=(6, 0))
        tk.Button(body, text="이번 달 접수 현황 보고서 (엑셀 파일로 저장)", command=self.show_report, font=f,
                  relief="flat", bg="#e6efe9", padx=10).pack(fill="x", padx=14, pady=(4, 0))
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", padx=14, pady=(6, 0))
        tk.Button(row, text="저장", command=self.save, bg=GREEN, fg="white", font=f, relief="flat", padx=16).pack(side="left")
        tk.Button(row, text="되돌리기", command=self.load, font=f, relief="flat", padx=10).pack(side="left", padx=6)
        self.msg = tk.Label(body, text="", font=f, bg=BG, fg=MUTED, anchor="w", justify="left", wraplength=400)
        self.msg.pack(fill="x", padx=14, pady=(2, 12))
        self.load()
        self.refresh()
        self.poll_queue()
        self.root.update_idletasks()
        self._fit()

    def _fit(self, _event=None):
        """창 크기를 본문에 맞춘다 (본문이 바뀔 때마다 다시 부른다). 화면보다 길면 오른쪽에 스크롤바가 생겨 [저장] 이 잘리지 않는다."""
        need, w = self.body.winfo_reqheight(), self.body.winfo_reqwidth()
        avail = max(420, self.root.winfo_screenheight() - 140)
        self.canvas.configure(scrollregion=(0, 0, w, need), width=w, height=min(need, avail))
        if need > avail and not self.sbar.winfo_ismapped():
            self.sbar.pack(side="right", fill="y")
            self.root.bind_all("<MouseWheel>", lambda e: self.canvas.yview_scroll(int(-e.delta / 120), "units"))
        elif need <= avail and self.sbar.winfo_ismapped():
            self.sbar.pack_forget()

    # ── 설정 ──
    def load(self):
        c = order_guard._cfg()
        for k, _l, _t in FIELDS:
            self.vars[k].set(str(c[k]))
        self.retype.set(bool(c["require_amount_retype"]))
        self.org_only.set(c.get("requester_mode") == "org")
        self.paused.set(bool(c["paused"]))
        self.mode.set(c["pay_mode"])
        self.real.set(bool(c["allow_real_pay"]))
        self.auto.set(bool(c["auto_pay"]))
        self._auto_note()
        self.msg.config(text="")

    def save(self):
        c = order_guard._cfg()
        try:
            for k, label, t in FIELDS:
                raw = self.vars[k].get().strip().replace(",", "")
                c[k] = t(raw) if t is str else self._positive(label, raw)
        except ValueError as e:
            messagebox.showerror("확인해 주세요", str(e), parent=self.root)
            return
        if c["max_amount_per_order"] > c["max_amount_per_day"]:
            messagebox.showerror("확인해 주세요", "건당 상한이 하루 합계 상한보다 클 수 없습니다.", parent=self.root)
            return
        if c["approver"]:
            try:
                import order_teacher
                why = order_teacher.bad_recipient(c["approver"])
            except (Exception, SystemExit):
                why = ""
            if why:                                   # «전체»·그룹 이름이면 확인코드가 여러 사람에게 간다
                messagebox.showerror("확인해 주세요", f"결제 담당자 칸을 다시 확인해 주세요 — {why}.\n쿨메신저에 표시되는 한 사람의 이름만 적어 주세요.", parent=self.root)
                return
        c["require_amount_retype"] = self.retype.get()
        c["requester_mode"] = "org" if self.org_only.get() else "free"
        c["paused"] = self.paused.get()
        before = order_guard._cfg().get("requester_mode", "free")
        order_guard.save_cfg(c)
        self.msg.config(text="저장했습니다 " + datetime.now().strftime("%H:%M:%S"), fg=GREEN)
        self.refresh()
        if c["requester_mode"] != before or c["requester_mode"] == "org" or getattr(self, "_sync_failed", False):
            self._sync_roster()                       # 지난번에 올리지 못했으면 다시 시도한다

    def _sync_roster(self):
        """«조직도 사람만» 설정과 명단을 접수 화면 서버에 올린다 (네트워크라 따로 돌린다)"""
        self.msg.config(text="접수 화면에 이름 제한을 올리는 중…", fg=MUTED)

        def work():
            try:
                import order_teacher
                ok, text = order_teacher.sync_roster()
            except (Exception, SystemExit):
                ok, text = False, "잘못하신 게 아닙니다. 접수함에 올리지 못했습니다. 접수함 연결을 확인하고 [저장] 을 다시 눌러 주세요."
            self._sync_failed = not ok
            self.root.after(0, lambda: (self.msg.config(text=text, fg=GREEN if ok else AMBER),
                                        None if ok else messagebox.showinfo("접수 화면 이름 제한", text, parent=self.root)))
        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _positive(label, raw):
        if not raw.isdigit() or int(raw) <= 0:
            raise ValueError(f"«{label}» 은 1 이상의 숫자로 적어 주세요.")
        return int(raw)

    def _mode_changed(self):
        c = order_guard._cfg()
        c["pay_mode"] = self.mode.get()
        order_guard.save_cfg(c)
        self._auto_note()

    def _real_changed(self):
        if self.real.get() and not messagebox.askyesno(
                "실결제 허용", "허용하면 «진행» 승인된 건에 대해 결제가 실제로 진행될 수 있습니다.\n"
                "(건당·하루 상한과 승인 확인은 그대로 적용됩니다)\n\n허용할까요?"):
            self.real.set(False)
            return
        c = order_guard._cfg()
        c["allow_real_pay"] = self.real.get()
        if not self.real.get():
            c["auto_pay"] = False                 # 실결제 허용을 끄면 자동 결제도 함께 꺼진다
            self.auto.set(False)
        order_guard.save_cfg(c)
        self._auto_note()

    def _auto_note(self):
        import order_secret
        c = order_guard._cfg()
        why = order_guard.auto_pay_blocker(c, order_secret.exists()) if c["auto_pay"] else None
        pw = "결제 비밀번호: 저장됨 ✅" if order_secret.exists() else "결제 비밀번호: 아직 저장 안 함"
        if not c["auto_pay"]:
            txt = f"꺼져 있습니다. 켜려면 «실결제 허용» + «자동 입력» + 비밀번호 저장이 필요합니다. ({pw})"
        elif why:
            txt = f"켜 두었지만 아직 결제하지 않습니다 — {why}. ({pw})"
        else:
            txt = f"조건이 모두 맞습니다. «자동 결제 감시 켜기» 창이 켜져 있는 동안 작동합니다. ({pw})"
        self.auto_note.config(text=txt)

    def _auto_changed(self):
        import order_secret
        c = order_guard._cfg()
        if self.auto.get():
            miss = []
            if not c["allow_real_pay"]:
                miss.append("«실결제 허용» 을 먼저 켜 주세요")
            if c["pay_mode"] != "web":
                miss.append("결제 방식을 «자동 입력» 으로 바꿔 주세요 (ISP 창이 웹 화면일 때만 가능)")
            if not order_secret.exists():
                miss.append("«결제 비밀번호 저장…» 으로 비밀번호를 먼저 저장해 주세요")
            if miss:
                messagebox.showinfo("먼저 필요한 것", "잘못하신 게 아닙니다. 자동 결제를 켜기 전에:\n\n- " + "\n- ".join(miss), parent=self.root)
                self.auto.set(False)
                return
            if not messagebox.askyesno(
                    "자동 결제 켜기", "켜면 «진행» 답장이 확인된 11번가 건은 사람이 단추를 누르지 않아도 결제됩니다.\n"
                    "(승인 확인·금액 일치·건당/하루 한도·일시정지는 그대로 적용됩니다. 옥션은 사람이 합니다.)\n\n"
                    "처음에는 건당·하루 한도를 낮게 두고 시작하세요. 켤까요?", parent=self.root):
                self.auto.set(False)
                return
        c["auto_pay"] = self.auto.get()
        order_guard.save_cfg(c)
        self._auto_note()

    def save_secret(self):
        import order_secret
        win = tk.Toplevel(self.root)
        win.title("결제 비밀번호 저장")
        win.attributes("-topmost", True)
        win.configure(bg=BG)
        f = ("Malgun Gothic", 10)
        tk.Label(win, text="결제창(ISP) 인증서 비밀번호를 직접 입력하세요.\n이 PC 의 윈도우 자격 증명(keyring)에만 저장됩니다.\nAI 채팅창에는 절대 적지 마세요.",
                 font=f, bg=BG, justify="left").pack(padx=14, pady=(12, 6))
        v1, v2 = tk.StringVar(), tk.StringVar()
        for lab, v in (("비밀번호", v1), ("한 번 더", v2)):
            r = tk.Frame(win, bg=BG)
            r.pack(padx=14, pady=2, fill="x")
            tk.Label(r, text=lab, font=f, bg=BG, width=9, anchor="w").pack(side="left")
            tk.Entry(r, textvariable=v, show="●", font=f, width=22).pack(side="left")
        info = tk.Label(win, text="", font=f, bg=BG, fg=AMBER)
        info.pack(padx=14)

        def ok():
            a, b = v1.get(), v2.get()
            if not a or a != b:
                info.config(text="두 칸이 다르거나 비어 있습니다.")
                return
            order_secret.save(a)
            v1.set(""); v2.set("")
            win.destroy()
            self._auto_note()
            self.msg.config(text="결제 비밀번호를 저장했습니다.", fg=GREEN)
        tk.Button(win, text="저장", command=ok, bg=GREEN, fg="white", font=f, relief="flat", padx=16).pack(pady=(6, 12))
        win.grab_set()

    def forget_secret(self):
        import order_secret
        if messagebox.askyesno("지우기", "저장된 결제 비밀번호를 지울까요?\n(자동 결제는 비밀번호가 없으면 작동하지 않습니다.)", parent=self.root):
            order_secret.delete()
            self._auto_note()

    def start_autopay(self):
        import os
        import subprocess
        if not messagebox.askyesno("자동 결제 감시", "새 검은 창을 열어 쿨메신저 «진행» 답장을 20초마다 확인합니다.\n"
                                   "이 창을 켜 두는 동안만 자동 결제가 작동하며, 닫으면 멈춥니다.\n\n켤까요?", parent=self.root):
            return
        subprocess.Popen(["cmd", "/k", sys.executable, "-X", "utf8", "order_autopay.py"],
                         cwd=os.path.dirname(os.path.abspath(__file__)), creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))

    def start_checkout(self):
        a = order_guard.latest_approval(mall="11st")
        if not a:
            messagebox.showinfo("승인된 건 없음", "쓸 수 있는 11번가 «진행» 승인이 없습니다 (없거나 유효 시간이 지났습니다).\n"
                                "옥션 건은 이 단추가 아니라 주문서 준비(order_pay_auction.py)로 진행합니다.", parent=self.root)
            return
        c = order_guard._cfg()
        real = c["allow_real_pay"] and not c["paused"]
        if not messagebox.askyesno("결제 진행", f"11번가 · {a['amount']:,}원\n방식: "
                                   f"{'사람이 입력' if c['pay_mode'] == 'manual' else '자동 입력'}\n"
                                   + ("★ 실결제로 진행합니다." if real else "연습 모드입니다 (아무것도 결제되지 않습니다).") + "\n\n새 검은 명령 창을 열까요?"):
            return
        import os
        import subprocess
        cmd = [sys.executable, "-X", "utf8", "order_checkout.py", "--접수번호", a["no"],
               "--금액", str(a["amount"]), "--방식", c["pay_mode"]]
        if real:
            cmd.append("--실결제")
        subprocess.Popen(["cmd", "/k"] + cmd, cwd=os.path.dirname(os.path.abspath(__file__)),
                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))

    def show_report(self):
        import order_report
        rep = order_report.build(list(order_report._read().values()), datetime.now().strftime("%Y-%m"), _pending_counts_raw())
        if not rep["건수"]:
            messagebox.showinfo("접수 현황", "이번 달에 기록된 접수가 없습니다.\n(접수를 «검증» 할 때부터 기록이 쌓입니다)")
            return
        p = order_report.save_csv(rep)
        lines = [f"접수 {rep['건수']}건 · 견적 총액 {rep['견적총액']:,}원", "판정: " + ", ".join(f"{k} {v}건" for k, v in rep["판정"].items())]
        if rep["주의분류"]:
            lines.append("확인필요·반려 이유: " + ", ".join(f"{k} {v}번" for k, v in rep["주의분류"].items()))
        messagebox.showinfo("이번 달 접수 현황", "\n".join(lines) + f"\n\nCSV(엑셀로 열림)를 저장했습니다:\n{p}")

    # ── 승인 요청 · «진행» 답장 확인 창 ──
    def open_notify(self):
        if getattr(self, "ntf", None) is not None and self.ntf.winfo_exists():
            self.ntf.lift()
            return
        import os
        import subprocess
        f = ("Malgun Gothic", 10)
        win = self.ntf = tk.Toplevel(self.root)
        win.title("승인 요청 · 답장 확인")
        win.configure(bg=BG)
        win.attributes("-topmost", True)
        win.resizable(False, False)
        tk.Label(win, text="결제 담당자에게 «승인 요청» 쪽지를 쓰고, «진행» 답장을 확인합니다.\n확인코드는 화면에 나오지 않고 쪽지 본문에만 들어갑니다.",
                 font=("Malgun Gothic", 9), bg=BG, fg=MUTED, justify="left", anchor="w").pack(fill="x", padx=14, pady=(10, 4))
        form = tk.Frame(win, bg=BG)
        form.pack(fill="x", padx=14)
        no_v, amt_v, mall_v = tk.StringVar(), tk.StringVar(), tk.StringVar(value="11번가")
        for r, (label, var) in enumerate((("접수번호 (예 261219-001)", no_v), ("주문서 결제 금액(원)", amt_v))):
            tk.Label(form, text=label, font=f, bg=BG, anchor="w").grid(row=r, column=0, sticky="w", pady=2)
            tk.Entry(form, textvariable=var, font=f, width=18).grid(row=r, column=1, padx=6, pady=2)
        tk.Label(form, text="쇼핑몰", font=f, bg=BG, anchor="w").grid(row=2, column=0, sticky="w", pady=2)
        tk.OptionMenu(form, mall_v, "11번가", "옥션").grid(row=2, column=1, sticky="w", padx=6)
        here = os.path.dirname(os.path.abspath(__file__))

        def args():
            no, amt = no_v.get().strip(), re.sub(r"[,\s원]", "", amt_v.get())
            if not re.fullmatch(r"\d{6}-\d{3}", no) or not amt.isdigit() or int(amt) <= 0:
                messagebox.showinfo("입력 확인", "접수번호(예 261219-001)와 금액(숫자)을 확인해 주세요.", parent=win)
                return None
            return no, amt, "auction" if mall_v.get() == "옥션" else "11st"

        def request(send):
            a = args()
            if not a:
                return
            if send and not messagebox.askyesno("보내기 확인", f"접수 {a[0]} · {mall_v.get()} · {int(a[1]):,}원\n승인 요청을 결제 담당자에게 «바로 보냅니다».\n계속할까요?", parent=win):
                return
            cmd = [sys.executable, "-X", "utf8", "order_notify.py", "요청", a[0], a[1], "--몰", a[2]] + (["--보내기"] if send else [])
            subprocess.Popen(["cmd", "/k"] + cmd, cwd=here, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))

        def check():
            import order_notify
            try:
                approved, rejected = order_notify.check()
            except BaseException as e:
                messagebox.showinfo("답장 확인", "잘못하신 게 아닙니다. 받은 쪽지를 읽지 못했습니다.\n쿨메신저를 켜고 로그인한 뒤 다시 눌러 주세요.", parent=win)
                return
            lines = [f"✓ 승인됨 — 접수 {x['no']} · {order_notify.MALL_NAMES.get(x['mall'], '')} · {x['amount']:,}원" for x in approved]
            lines += [f"✗ 승인 안 됨 — 접수 {x['no'] or '?'}: {x['reason']}" for x in rejected]
            messagebox.showinfo("«진행» 답장 확인", "\n".join(lines) if lines else "새 «진행» 답장이 없습니다.", parent=win)
            self.refresh()

        bf = tk.Frame(win, bg=BG)
        bf.pack(fill="x", padx=14, pady=(8, 0))
        tk.Button(bf, text="요청 쪽지 쓰기 (보내지 않음)", command=lambda: request(False), font=f, relief="flat", bg="#e6efe9", padx=8).pack(side="left")
        tk.Button(bf, text="바로 보내기", command=lambda: request(True), font=f, relief="flat", bg="#f3e6d8", padx=8).pack(side="left", padx=6)
        tk.Button(win, text="«진행» 답장 확인", command=check, bg=GREEN, fg="white", font=f, relief="flat", padx=12).pack(anchor="w", padx=14, pady=(8, 0))
        ttk.Separator(win).pack(fill="x", padx=14, pady=(10, 4))
        import order_teacher
        left = tk.Label(win, font=f, bg=BG, fg=INK, anchor="w")
        left.pack(fill="x", padx=14)

        def show_left():
            n = order_teacher.pending()
            left.config(text=f"접수한 선생님께 보낼 알림: {n}통 밀려 있음" if n else "접수한 선생님께 보낼 알림: 없음")

        def teacher(send):
            if not order_teacher.pending():
                messagebox.showinfo("접수자 알림", "보낼 알림이 없습니다.", parent=win)
                return
            if send and not messagebox.askyesno("보내기 확인", f"밀린 알림 {order_teacher.pending()}통(최대 10통)을\n접수한 선생님들께 «바로 보냅니다».\n계속할까요?", parent=win):
                return
            subprocess.Popen(["cmd", "/k", sys.executable, "-X", "utf8", "order_teacher.py", "알림"] + (["--보내기"] if send else []),
                             cwd=here, creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            for ms in (8000, 30000, 90000):
                win.after(ms, show_left)                  # 보내는 데 걸리는 시간이 달라서 몇 번 다시 센다
        show_left()
        tf = tk.Frame(win, bg=BG)
        tf.pack(fill="x", padx=14, pady=(4, 0))
        tk.Button(tf, text="접수자 알림 쓰기 (보내지 않음, 한 통씩)", command=lambda: teacher(False), font=f, relief="flat", bg="#e6efe9", padx=8).pack(side="left")
        tk.Button(tf, text="바로 보내기", command=lambda: teacher(True), font=f, relief="flat", bg="#f3e6d8", padx=8).pack(side="left", padx=6)
        tk.Button(win, text="닫기", command=win.destroy, font=f, relief="flat", padx=14).pack(pady=(6, 12))

    # ── 계정·연결 설정 창 ──
    def open_accounts(self):
        if getattr(self, "acc", None) is not None and self.acc.winfo_exists():
            self.acc.lift()
            return
        import order_account
        import order_collect
        f = ("Malgun Gothic", 10)
        win = self.acc = tk.Toplevel(self.root)
        win.title("계정·연결 설정")
        win.configure(bg=BG)
        win.attributes("-topmost", True)
        win.resizable(False, False)

        def head(text):
            tk.Label(win, text=text, font=("Malgun Gothic", 10, "bold"), bg=BG, fg=INK, anchor="w").pack(fill="x", padx=14, pady=(10, 0))

        def note(text):
            tk.Label(win, text=text, font=("Malgun Gothic", 9), bg=BG, fg=MUTED, anchor="w", justify="left",
                     wraplength=420).pack(fill="x", padx=14)

        # 1. 접수함 연결
        head("1. 접수함 연결 (구글 시트 접수함)")
        conn = tk.Label(win, font=f, bg=BG, anchor="w")
        conn.pack(fill="x", padx=14)
        note("주소는 앱스크립트 «웹 앱» 주소(…/exec 로 끝남), 열쇠는 접수함 시트 «설정» 탭 B2 칸입니다. 열쇠는 이 컴퓨터 안에만 저장되고 화면에 다시 보이지 않습니다.")
        form = tk.Frame(win, bg=BG)
        form.pack(fill="x", padx=14, pady=4)
        url_v, key_v = tk.StringVar(), tk.StringVar()
        tk.Label(form, text="접수 주소", font=f, bg=BG, fg=INK).grid(row=0, column=0, sticky="w", pady=2)
        tk.Entry(form, textvariable=url_v, width=34, font=f).grid(row=0, column=1, padx=(10, 0))
        tk.Label(form, text="결제용 열쇠", font=f, bg=BG, fg=INK).grid(row=1, column=0, sticky="w", pady=2)
        tk.Entry(form, textvariable=key_v, width=34, font=f, show="●").grid(row=1, column=1, padx=(10, 0))
        msg1 = tk.Label(win, text="", font=("Malgun Gothic", 9), bg=BG, anchor="w", justify="left", wraplength=420)

        def conn_text():
            ok = order_collect.connected()
            conn.config(text="연결됨 ✅ (바꾸려면 아래에 새로 적고 저장)" if ok else "아직 연결 안 됨 ⚠️", fg=GREEN if ok else AMBER)
        conn_text()

        def save_conn():
            msg1.config(text="접수함에 물어보는 중…", fg=MUTED)
            win.update_idletasks()
            try:
                order_collect.save_connection(url_v.get(), key_v.get())
            except Exception as e:
                msg1.config(text=f"잘못하신 게 아닙니다. {e}", fg=AMBER)
                return
            key_v.set("")
            url_v.set("")
            msg1.config(text="연결을 확인하고 저장했습니다 ✅", fg=GREEN)
            conn_text()
            self.poll_queue()
        tk.Button(win, text="연결 확인하고 저장", command=save_conn, bg=GREEN, fg="white", font=f, relief="flat", padx=12).pack(anchor="w", padx=14, pady=(2, 0))
        msg1.pack(fill="x", padx=14)
        ttk.Separator(win).pack(fill="x", padx=14, pady=6)

        # 2. 쇼핑몰 로그인 계정
        head("2. 쇼핑몰 로그인 계정 (11번가 · 옥션)")
        note("계정 이름·비밀번호는 이 프로그램이 읽거나 저장하지 않습니다. 전용 크롬 창에서 선생님이 직접 로그인합니다.")
        labels = {}
        for mall, m in order_account.MALLS.items():
            line = tk.Frame(win, bg=BG)
            line.pack(fill="x", padx=14, pady=3)
            tk.Label(line, text=m["이름"], font=("Malgun Gothic", 10, "bold"), bg=BG, fg=INK, width=6, anchor="w").pack(side="left")
            st = tk.Label(line, font=("Malgun Gothic", 9), bg=BG, fg=MUTED, width=16, anchor="w")
            st.pack(side="left")
            labels[mall] = st

            def do_open(mall=mall):
                try:
                    order_account.open_mall(mall)
                    msg2.config(text="전용 크롬 창을 열었습니다. 그 창에서 로그인해 주세요.", fg=GREEN)
                except Exception as e:
                    msg2.config(text=f"잘못하신 게 아닙니다. {e}", fg=AMBER)
                refresh_states()

            def do_forget(mall=mall):
                name = order_account.MALLS[mall]["이름"]
                if not messagebox.askyesno("계정 바꾸기", f"{name} 전용 창의 로그인 기록을 지웁니다.\n(장바구니·주문 내역은 쇼핑몰에 그대로 있습니다)\n"
                                           "지운 뒤 «로그인 창 열기» 로 다른 계정으로 로그인하세요.\n\n지울까요?", parent=win):
                    return
                try:
                    order_account.forget_login(mall)
                    msg2.config(text=f"{name} 로그인 기록을 지웠습니다. «로그인 창 열기» 로 새로 로그인하세요.", fg=GREEN)
                except Exception as e:
                    msg2.config(text=f"잘못하신 게 아닙니다. {e}", fg=AMBER)
                refresh_states()
            tk.Button(line, text="로그인 창 열기", command=do_open, font=("Malgun Gothic", 9), relief="flat", bg="#e6efe9").pack(side="left", padx=2)
            tk.Button(line, text="다른 계정으로 바꾸기", command=do_forget, font=("Malgun Gothic", 9), relief="flat", bg="#f3e6d8").pack(side="left", padx=2)
        msg2 = tk.Label(win, text="", font=("Malgun Gothic", 9), bg=BG, anchor="w", justify="left", wraplength=420)
        msg2.pack(fill="x", padx=14)

        def refresh_states():
            if not win.winfo_exists():
                return
            for mall, lab in labels.items():
                lab.config(text=order_account.mall_state(mall))
            win.after(4000, refresh_states)
        refresh_states()
        ttk.Separator(win).pack(fill="x", padx=14, pady=6)
        note("결제 담당자(쿨메신저 이름)와 상한은 메인 창에서 바꾸고 [저장] 을 누르세요.")
        tk.Button(win, text="닫기", command=win.destroy, font=f, relief="flat", padx=14).pack(pady=(6, 12))

    def _toggle_pause(self):
        c = order_guard._cfg()
        c["paused"] = self.paused.get()
        order_guard.save_cfg(c)
        self.refresh()

    # ── 현황 ──
    def refresh(self):
        c = order_guard._cfg()
        st = order_guard.status()
        if c["paused"]:
            self.status.config(text="● 품의결제 AI 에이전트 일시정지", fg=AMBER)
            self.sub.config(text="«진행» 승인을 받지 않는 중입니다")
        elif not c["approver"]:
            self.status.config(text="● 품의결제 AI 에이전트 — 설정 필요", fg=AMBER)
            self.sub.config(text="결제 담당자를 아래에 적고 저장하세요")
        else:
            self.status.config(text="● 품의결제 AI 에이전트 운영중", fg=GREEN)
            self.sub.config(text="«진행» 승인 대기 · 결제 담당자 설정됨")
        n, tot = st["오늘_승인건수"], st["오늘_승인합계"]
        self.stats.config(text=f"오늘 승인  {n} / {c['max_orders_per_day']}건\n오늘 합계  {tot:,} / {c['max_amount_per_day']:,}원")
        a = order_guard.latest_approval()
        mall = {"11st": "11번가", "auction": "옥션"}.get((a or {}).get("mall"), "")
        self.pending.config(text=(f"승인 대기 결제: {mall} {a['amount']:,}원" if a else "승인 대기 결제: 없음"))
        if getattr(self, "_t_ref", None):
            self.root.after_cancel(self._t_ref)          # 저장·답장 확인에서 다시 불러도 타이머가 겹쳐 쌓이지 않게
        self._t_ref = self.root.after(5000, self.refresh)

    def poll_queue(self):
        def work():
            q = _pending_counts()
            if q is None:
                t = "접수함 대기  —  (연결 안 됨)"
            else:
                t = "접수함 대기  " + (", ".join(f"{k} {v}건" for k, v in q.items()) or "없음")
            self.root.after(0, lambda: self.queue.config(text=t))
        threading.Thread(target=work, daemon=True).start()
        if getattr(self, "_t_poll", None):
            self.root.after_cancel(self._t_poll)
        self._t_poll = self.root.after(60000, self.poll_queue)


def main(argv):
    root = tk.Tk()
    w = Widget(root)
    if "--shot" in argv:
        from PIL import ImageGrab
        root.update()

        def shot():
            k = ImageGrab.grab().size[0] / root.winfo_screenwidth()      # 화면 배율(125% 등)을 곱해야 창 전체가 찍힌다
            x, y, w, h = root.winfo_rootx(), root.winfo_rooty(), root.winfo_width(), root.winfo_height()
            ImageGrab.grab(bbox=(int(x * k), int(y * k), int((x + w) * k), int((y + h) * k))).save(argv[argv.index("--shot") + 1])
            root.destroy()
        root.after(600, shot)
    root.mainloop()


if __name__ == "__main__":
    main(sys.argv[1:])
