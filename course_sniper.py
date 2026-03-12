#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
SMU course sniper (direct kcrwdm mode)
"""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, List

import requests


@dataclass
class TargetCourse:
    kcrwdm: str
    kcmc: str = ""
    qz: str = "-1"
    xxyqdm: str = "hlct"


CONFIG = {
    "base_url": "https://zhjw.smu.edu.cn",
    "choose_api": "/new/student/xsxk/xklx/10/add",
    "method": "POST",
    "headers": {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Referer": "https://zhjw.smu.edu.cn/xsxk.html?xklxdm=10&mode=list&bp=/",
        "Origin": "https://zhjw.smu.edu.cn",
        "X-Requested-With": "XMLHttpRequest",
    },
    "cookie": "",
    "start_time": "2026-03-16 12:59:50",
    "workers": 3,
    "interval": 0.4,
    "max_attempts": 500,
    "payload_template": {
        "qz": "-1",
        "xxyqdm": "hlct",
    },
    "targets": [

        {
            "kcrwdm": "12990174",
            "kcmc": "人文与医学",
            "qz": "-1",
            "xxyqdm": "hlct",
        }
        ,
        {
            "kcrwdm": "12990169",
            "kcmc": "走进故宫",
            "qz": "-1",
            "xxyqdm": "hlct",
        }
        ,
        {
            "kcrwdm": "12990168",
            "kcmc": "伟大的《红楼梦》",
            "qz": "-1",
            "xxyqdm": "hlct",
        }
    ],
    "success_keywords": ['"code":0', "选课成功", "操作成功"],
    "stop_keywords": ["您已经选了该门课程"],
    "full_keywords": ["课容量已满", "人数已满", "冲突", "已选", "重复", "你的手速貌似有点快"],
    "log_file": "sniper_log.jsonl",
}


class CourseSniper:
    def __init__(self, cfg: Dict):
        self.cfg = cfg
        self.stop_event = threading.Event()
        self.lock = threading.Lock()
        self.session = requests.Session()
        self.session.headers.update(cfg["headers"])
        if cfg.get("cookie"):
            self.session.headers["Cookie"] = self.normalize_cookie(cfg["cookie"])

    @staticmethod
    def normalize_cookie(cookie: str) -> str:
        c = cookie.strip()
        if not c:
            return c
        if "=" not in c and ";" not in c:
            return f"JSESSIONID={c}"
        return c

    def log(self, event: str, data: Dict):
        payload = {
            "ts": datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3],
            "event": event,
            **data,
        }
        line = json.dumps(payload, ensure_ascii=False)
        with self.lock:
            print(line)
            with Path(self.cfg["log_file"]).open("a", encoding="utf-8") as f:
                f.write(line + "\n")

    def wait_until_start(self):
        start_time = self.cfg.get("start_time", "").strip()
        if not start_time:
            return
        dt = datetime.strptime(start_time, "%Y-%m-%d %H:%M:%S")
        while True:
            now = datetime.now()
            if now >= dt:
                return
            left = (dt - now).total_seconds()
            if int(left) % 2 == 0:
                self.log("countdown", {"seconds_left": round(left, 2)})
            time.sleep(0.2)

    def build_payload(self, target: TargetCourse) -> Dict:
        p = dict(self.cfg["payload_template"])
        p["kcrwdm"] = target.kcrwdm
        if target.kcmc:
            p["kcmc"] = target.kcmc
        if target.qz:
            p["qz"] = target.qz
        if target.xxyqdm:
            p["xxyqdm"] = target.xxyqdm
        return p

    def request_once(self, target: TargetCourse, worker_id: int, attempt: int) -> bool:
        url = self.cfg["base_url"].rstrip("/") + self.cfg["choose_api"]
        payload = self.build_payload(target)
        method = self.cfg["method"].upper()

        try:
            if method == "POST":
                resp = self.session.post(url, data=payload, timeout=5)
            else:
                resp = self.session.get(url, params=payload, timeout=5)
            text = resp.text
        except Exception as e:
            self.log(
                "network_error",
                {
                    "worker": worker_id,
                    "attempt": attempt,
                    "course": target.kcmc or target.kcrwdm,
                    "error": str(e),
                },
            )
            return False

        success = False
        should_stop = False
        resp_message = ""
        code = None
        try:
            obj = resp.json()
            if isinstance(obj, dict):
                code = obj.get("code")
                success = code == 0
                resp_message = str(obj.get("message", ""))
                if any(k in resp_message for k in self.cfg.get("stop_keywords", [])):
                    should_stop = True
        except Exception:
            pass

        if success or should_stop or any(k in text for k in self.cfg["success_keywords"]):
            self.log(
                "success" if success else "stop",
                {
                    "worker": worker_id,
                    "attempt": attempt,
                    "course": target.kcmc or target.kcrwdm,
                    "status": resp.status_code,
                    "code": code,
                    "message": resp_message,
                    "snippet": text[:180],
                },
            )
            return True

        hit_full = next((k for k in self.cfg["full_keywords"] if k in text), "")
        self.log(
            "retry",
            {
                "worker": worker_id,
                "attempt": attempt,
                "course": target.kcmc or target.kcrwdm,
                "status": resp.status_code,
                "code": code,
                "hint": hit_full,
                "snippet": text[:120],
            },
        )
        return False

    def worker(self, worker_id: int, targets: List[TargetCourse]):
        attempts = 0
        idx = 0
        max_attempts = self.cfg["max_attempts"]
        interval = self.cfg["interval"]

        while (not self.stop_event.is_set()) and attempts < max_attempts:
            target = targets[idx % len(targets)]
            attempts += 1

            ok = self.request_once(target, worker_id, attempts)
            if ok:
                self.stop_event.set()
                return

            idx += 1
            time.sleep(interval)

        self.log("worker_exit", {"worker": worker_id, "attempts": attempts})

    def run(self):
        if not self.session.headers.get("Cookie"):
            cookie = input("请输入登录后完整 Cookie: ").strip()
            self.session.headers["Cookie"] = self.normalize_cookie(cookie)

        raw_targets = self.cfg.get("targets") or []
        targets = [TargetCourse(**t) for t in raw_targets]
        if not targets:
            raise ValueError("CONFIG['targets'] 不能为空")
        if any((not t.kcrwdm) or t.kcrwdm.startswith("TODO") for t in targets):
            raise ValueError("请先填写 targets 里的 kcrwdm")

        self.log(
            "start",
            {
                "workers": self.cfg["workers"],
                "target_count": len(targets),
                "start_time": self.cfg.get("start_time") or "immediate",
            },
        )

        self.wait_until_start()

        threads = []
        for i in range(self.cfg["workers"]):
            t = threading.Thread(target=self.worker, args=(i + 1, targets), daemon=True)
            threads.append(t)
            t.start()

        for t in threads:
            t.join()

        self.log("done", {"success": self.stop_event.is_set()})


if __name__ == "__main__":
    sniper = CourseSniper(CONFIG)
    sniper.run()
