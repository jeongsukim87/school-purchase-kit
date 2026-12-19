# -*- coding: utf-8 -*-
"""쇼핑몰 로그인 계정 바꾸기 도우미 (위젯의 «계정·연결 설정» 이 부른다). 비밀번호는 다루지 않는다.

  open_mall(mall)    11번가·옥션 전용 크롬 창을 열고 로그인 화면으로 보낸다 (선생님이 직접 로그인·로그아웃)
  forget_login(mall) 그 전용 창에 남은 로그인 기록을 지운다 (창이 닫혀 있어야 한다) → 다른 계정으로 새로 로그인
  mall_state(mall)   «창 열림 / 로그인 기록 있음 / 없음» 만 알려 준다 (계정 이름은 읽지 않는다)
"""
import os
import shutil
import socket
import subprocess

import order_pay

MALLS = {
    "11st": {"이름": "11번가", "port": 9333, "profile": order_pay.CONFIG_DIR / "chrome_11st",
             "url": "https://login.11st.co.kr/auth/front/login.tmall"},
    "auction": {"이름": "옥션", "port": 9334, "profile": order_pay.CONFIG_DIR / "chrome_auction",
                "url": "https://memberssl.auction.co.kr/Authenticate/default.aspx"},
}


def _open_port(port):
    s = socket.socket()
    s.settimeout(0.5)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def mall_state(mall):
    m = MALLS[mall]
    if _open_port(m["port"]):
        return "창 열림"
    prof = m["profile"]
    return "로그인 기록 있음" if prof.exists() and any(prof.iterdir()) else "기록 없음"


def open_mall(mall):
    """전용 크롬 창을 연다(이미 열려 있으면 그 창에 로그인 화면 탭만 더 연다). 실패하면 RuntimeError"""
    m = MALLS[mall]
    exe = next((c for c in order_pay.CHROMES if os.path.exists(c)), None)
    if not exe:
        raise RuntimeError("크롬을 찾지 못했습니다.")
    m["profile"].mkdir(parents=True, exist_ok=True)
    subprocess.Popen([exe, f"--remote-debugging-port={m['port']}", f"--user-data-dir={m['profile']}",
                      "--start-maximized", m["url"]])


def forget_login(mall):
    """전용 창의 로그인 기록(프로필 폴더)을 지운다. 창이 열려 있으면 RuntimeError — 먼저 그 크롬 창을 닫아야 한다."""
    m = MALLS[mall]
    if _open_port(m["port"]):
        raise RuntimeError(f"{m['이름']} 전용 크롬 창이 열려 있습니다. 창을 닫은 뒤 다시 눌러 주세요.")
    if m["profile"].exists():
        shutil.rmtree(m["profile"])
