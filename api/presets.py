# -*- coding: utf-8 -*-
"""
Vercel 서버리스 함수: 종목 추가/최신화 데이터(PRESETS 오버라이드)를 Vercel Blob에 저장/조회 (/api/presets).
지금까지는 이 데이터가 localStorage(기기별)에만 저장돼서 PC에서 추가한 종목이 폰에는 안 보였는데,
여기에 공용 저장소를 두고 페이지 로드 시 여기서도 받아오게 해서 기기 간에 보이게 함.
동시 저장 충돌은 "마지막 저장이 이김"으로 단순하게 처리(별도 병합 로직 없음 - 개인용 앱이라 충돌 가능성 낮음).
"""
import json
from http.server import BaseHTTPRequestHandler

import requests
import vercel_blob

BLOB_PATHNAME = "backtest-tool-presets-overrides.json"


def _find_blob_url():
    result = vercel_blob.list({"prefix": BLOB_PATHNAME, "limit": "1"})
    for b in result.get("blobs", []) or []:
        if b.get("pathname") == BLOB_PATHNAME:
            return b.get("url")
    return None


def _load_existing():
    url = _find_blob_url()
    if not url:
        return {}
    resp = requests.get(url, timeout=15)
    resp.raise_for_status()
    return resp.json()


def merge_partial(existing, data):
    """_partial=True인 POST를 기존 저장본에 병합한다.

    저장본 전체가 4.4MB를 넘어 Vercel 함수 요청 크기 제한(413)에 걸리므로,
    새 종목 몇 개만 보내는 부분 저장이 필요하다. 플래그가 없는 POST는 기존처럼
    전체 교체로 동작한다(프론트 동작 불변).
    """
    merged = dict(existing)
    for key in ("presets", "marketCap", "mvStrategyPresets", "penStrategyPresets"):
        if isinstance(data.get(key), dict):
            combined = dict(merged.get(key) or {})
            combined.update(data[key])
            merged[key] = combined
    if isinstance(data.get("infoList"), list):
        by_code = {p.get("code"): p for p in merged.get("infoList") or []}
        for p in data["infoList"]:
            by_code[p.get("code")] = p
        merged["infoList"] = list(by_code.values())
    # 삭제 목록: 부분 저장에서는 기존 목록에 더하고, 해당 종목 데이터는 지운다.
    # 다시 추가하는 종목은 presets에 실려 오므로 삭제 목록에서 빼준다.
    deleted = set(merged.get("deletedCodes") or [])
    deleted.update(data.get("deletedCodes") or [])
    deleted.difference_update((data.get("presets") or {}).keys())
    merged["deletedCodes"] = sorted(deleted)
    for code in deleted:
        (merged.get("presets") or {}).pop(code, None)
        (merged.get("marketCap") or {}).pop(code, None)
    for list_key, dict_key in (("deletedMvStrategyNames", "mvStrategyPresets"),
                               ("deletedPenStrategyNames", "penStrategyPresets")):
        names = set(merged.get(list_key) or [])
        names.update(data.get(list_key) or [])
        names.difference_update((data.get(dict_key) or {}).keys())
        merged[list_key] = sorted(names)
        for name in names:
            (merged.get(dict_key) or {}).pop(name, None)
    return merged


class handler(BaseHTTPRequestHandler):
    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")
        self.end_headers()

    def do_GET(self):
        try:
            url = _find_blob_url()
            if not url:
                self._send_json(200, {"presets": {}, "infoList": []})
                return
            resp = requests.get(url, timeout=15)
            resp.raise_for_status()
            self._send_json(200, resp.json())
        except Exception as e:
            self._send_json(500, {"error": str(e)})

    def do_POST(self):
        try:
            length = int(self.headers.get("Content-Length", 0) or 0)
            raw = self.rfile.read(length) if length else b"{}"
            data = json.loads(raw or b"{}")
            if data.pop("_partial", False):
                data = merge_partial(_load_existing(), data)
            body = json.dumps(data, ensure_ascii=False).encode("utf-8")
            vercel_blob.put(BLOB_PATHNAME, body, {
                "addRandomSuffix": "false", "allowOverwrite": "true", "contentType": "application/json",
            })
            self._send_json(200, {"ok": True})
        except Exception as e:
            self._send_json(500, {"error": str(e)})
