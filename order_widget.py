# -*- coding: utf-8 -*-
"""결제용 PC 위젯 — «품의결제 AI 에이전트 운영중» 표시 + 오늘 현황 + 결제 담당자가 고치는 설정.

  .\\.venv\\Scripts\\python.exe -X utf8 order_widget.py          띄운다 (항상 맨 위, 작은 창)
  .\\.venv\\Scripts\\python.exe -X utf8 order_widget.py --shot 경로.png   창을 그려 PNG 로 저장하고 끝낸다 (시험용)

보이는 것: 운영 상태(운영중/일시정지) · 오늘 승인 건수·합계 · 접수함 대기 건수(1분마다, 접수함 연결이 안 되어 있으면 «—»)
고칠 수 있는 것: 결제 담당자 · 건당 상한 · 하루 합계 상한 · 하루 건수 상한 · 확인코드 유효 시간 · 금액 되묻기 · 일시정지
  → [저장] 을 누르면 order_guard.json 에 바로 반영된다 (다음 «진행» 검사부터 새 값). 카드·비밀번호는 여기에 없다.
"""
import sys
import threading
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

import order_guard

GREEN, AMBER, INK, MUTED, BG = "#17615b", "#b26a00", "#1e3133", "#4d6265", "#f3f6f3"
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


class Widget:
    def __init__(self, root):
        self.root = root
        root.title("품의결제 AI 에이전트")
        root.configure(bg=BG)
        root.attributes("-topmost", True)
        root.resizable(False, False)
        f = ("Malgun Gothic", 10)
        self.status = tk.Label(root, font=("Malgun Gothic", 13, "bold"), bg=BG, anchor="w")
        self.status.pack(fill="x", padx=14, pady=(12, 0))
        self.sub = tk.Label(root, font=f, bg=BG, fg=MUTED, anchor="w")
        self.sub.pack(fill="x", padx=14)
        self.stats = tk.Label(root, font=f, bg=BG, fg=INK, anchor="w", justify="left")
        self.stats.pack(fill="x", padx=14, pady=(8, 4))
        self.queue = tk.Label(root, font=f, bg=BG, fg=INK, anchor="w", justify="left")
        self.queue.pack(fill="x", padx=14, pady=(0, 6))
        ttk.Separator(root).pack(fill="x", padx=14, pady=4)
        tk.Label(root, text="설정 (결제 담당자)", font=("Malgun Gothic", 10, "bold"), bg=BG, fg=INK, anchor="w").pack(fill="x", padx=14)
        form = tk.Frame(root, bg=BG)
        form.pack(fill="x", padx=14, pady=4)
        self.vars = {}
        for r, (k, label, _t) in enumerate(FIELDS):
            tk.Label(form, text=label, font=f, bg=BG, fg=INK, anchor="w").grid(row=r, column=0, sticky="w", pady=2)
            v = tk.StringVar()
            tk.Entry(form, textvariable=v, width=18, font=f, justify="right").grid(row=r, column=1, padx=(10, 0), pady=2)
            self.vars[k] = v
        self.retype = tk.BooleanVar()
        tk.Checkbutton(root, text="«진행» 에 금액을 다시 적게 함 (권장)", variable=self.retype, bg=BG, font=f, anchor="w").pack(fill="x", padx=12)
        self.paused = tk.BooleanVar()
        tk.Checkbutton(root, text="일시정지 (켜 두면 모든 «진행» 이 거절됩니다)", variable=self.paused, bg=BG, font=f, anchor="w",
                       command=self._toggle_pause).pack(fill="x", padx=12)
        ttk.Separator(root).pack(fill="x", padx=14, pady=4)
        tk.Label(root, text="결제 방식", font=("Malgun Gothic", 10, "bold"), bg=BG, fg=INK, anchor="w").pack(fill="x", padx=14)
        self.mode = tk.StringVar()
        for val, txt in (("manual", "사람이 입력 — 인증서 창까지 자동, 비밀번호·[결제진행] 은 사람이 (보안창이어도 가능)"),
                         ("web", "자동 입력 — 비밀번호를 CMD 창에서 받아 입력하고 [결제진행] 까지 (웹 화면일 때만)")):
            tk.Radiobutton(root, text=txt, value=val, variable=self.mode, bg=BG, font=f, anchor="w", justify="left",
                           wraplength=400, command=self._mode_changed).pack(fill="x", padx=12)
        self.real = tk.BooleanVar()
        tk.Checkbutton(root, text="실결제 허용 (꺼 두면 «연습» 만 됩니다)", variable=self.real, bg=BG, font=f, anchor="w",
                       command=self._real_changed).pack(fill="x", padx=12, pady=(4, 0))
        self.pay_btn = tk.Button(root, text="승인된 건 결제 진행 (CMD 창이 열립니다)", command=self.start_checkout, font=f,
                                 relief="flat", bg="#e6efe9", padx=10)
        self.pay_btn.pack(fill="x", padx=14, pady=(6, 0))
        self.pending = tk.Label(root, font=f, bg=BG, fg=MUTED, anchor="w")
        self.pending.pack(fill="x", padx=14)
        row = tk.Frame(root, bg=BG)
        row.pack(fill="x", padx=14, pady=(6, 12))
        tk.Button(row, text="저장", command=self.save, bg=GREEN, fg="white", font=f, relief="flat", padx=16).pack(side="left")
        tk.Button(row, text="되돌리기", command=self.load, font=f, relief="flat", padx=10).pack(side="left", padx=6)
        self.msg = tk.Label(row, text="", font=f, bg=BG, fg=MUTED)
        self.msg.pack(side="left", padx=6)
        self.load()
        self.refresh()
        self.poll_queue()

    # ── 설정 ──
    def load(self):
        c = order_guard._cfg()
        for k, _l, _t in FIELDS:
            self.vars[k].set(str(c[k]))
        self.retype.set(bool(c["require_amount_retype"]))
        self.paused.set(bool(c["paused"]))
        self.mode.set(c["pay_mode"])
        self.real.set(bool(c["allow_real_pay"]))
        self.msg.config(text="")

    def save(self):
        c = order_guard._cfg()
        try:
            for k, label, t in FIELDS:
                raw = self.vars[k].get().strip().replace(",", "")
                c[k] = t(raw) if t is str else self._positive(label, raw)
        except ValueError as e:
            messagebox.showerror("확인해 주세요", str(e))
            return
        if c["max_amount_per_order"] > c["max_amount_per_day"]:
            messagebox.showerror("확인해 주세요", "건당 상한이 하루 합계 상한보다 클 수 없습니다.")
            return
        c["require_amount_retype"] = self.retype.get()
        c["paused"] = self.paused.get()
        order_guard.save_cfg(c)
        self.msg.config(text="저장했습니다 " + datetime.now().strftime("%H:%M:%S"), fg=GREEN)
        self.refresh()

    @staticmethod
    def _positive(label, raw):
        if not raw.isdigit() or int(raw) <= 0:
            raise ValueError(f"«{label}» 은 1 이상의 숫자로 적어 주세요.")
        return int(raw)

    def _mode_changed(self):
        c = order_guard._cfg()
        c["pay_mode"] = self.mode.get()
        order_guard.save_cfg(c)

    def _real_changed(self):
        if self.real.get() and not messagebox.askyesno(
                "실결제 허용", "허용하면 «진행» 승인된 건에 대해 결제가 실제로 진행될 수 있습니다.\n"
                "(건당·하루 상한과 승인 확인은 그대로 적용됩니다)\n\n허용할까요?"):
            self.real.set(False)
            return
        c = order_guard._cfg()
        c["allow_real_pay"] = self.real.get()
        order_guard.save_cfg(c)

    def start_checkout(self):
        a = order_guard.latest_approval(mall="11st")
        if not a:
            messagebox.showinfo("승인된 건 없음", "쓸 수 있는 «진행» 승인이 없습니다 (없거나 유효 시간이 지났습니다).")
            return
        c = order_guard._cfg()
        real = c["allow_real_pay"] and not c["paused"]
        if not messagebox.askyesno("결제 진행", f"11번가 · {a['amount']:,}원\n방식: "
                                   f"{'사람이 입력' if c['pay_mode'] == 'manual' else '자동 입력'}\n"
                                   + ("★ 실결제로 진행합니다." if real else "연습 모드입니다 (아무것도 결제되지 않습니다).") + "\n\n새 CMD 창을 열까요?"):
            return
        import os
        import subprocess
        cmd = [sys.executable, "-X", "utf8", "order_checkout.py", "--접수번호", a["no"],
               "--금액", str(a["amount"]), "--방식", c["pay_mode"]]
        if real:
            cmd.append("--실결제")
        subprocess.Popen(["cmd", "/k"] + cmd, cwd=os.path.dirname(os.path.abspath(__file__)),
                         creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))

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
        self.pending.config(text=(f"승인 대기 결제: {a['amount']:,}원" if a else "승인 대기 결제: 없음"))
        self.root.after(5000, self.refresh)

    def poll_queue(self):
        def work():
            q = _pending_counts()
            if q is None:
                t = "접수함 대기  —  (연결 안 됨)"
            else:
                t = "접수함 대기  " + (", ".join(f"{k} {v}건" for k, v in q.items()) or "없음")
            self.root.after(0, lambda: self.queue.config(text=t))
        threading.Thread(target=work, daemon=True).start()
        self.root.after(60000, self.poll_queue)


def main(argv):
    root = tk.Tk()
    w = Widget(root)
    if "--shot" in argv:
        from PIL import ImageGrab
        root.update()
        root.after(600, lambda: (ImageGrab.grab(bbox=(root.winfo_rootx(), root.winfo_rooty(),
                                                      root.winfo_rootx() + root.winfo_width(),
                                                      root.winfo_rooty() + root.winfo_height())).save(argv[argv.index("--shot") + 1]),
                                 root.destroy()))
    root.mainloop()


if __name__ == "__main__":
    main(sys.argv[1:])
