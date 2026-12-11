# -*- coding: utf-8 -*-
"""group_new_books - 홈 화면에 "그룹별 신규 추가 도서"를 그룹마다 원하는 스타일로 보여주는 home_widget 플러그인.

- 그룹은 관리도구의 사이드바 그룹(library_groups)을 자동 인식한다.
- 관리자: 설정 화면(settings.html)에서 그룹 표시/순서/그룹별 스타일/배치(줄·탭·카드)를 정한다.
  설정은 코어 규칙대로 "지금 보고 있는 세션"의 DB에 저장되므로 세션마다 따로 정할 수 있다.
- 사용자: 위젯 아래 "내 홈 설정"에서 그룹 숨기기/순서/스타일/읽은 책 숨기기를 자기 계정에만 적용한다.
- 일반 사용자는 권한이 있는 카테고리(user_category_permissions)의 도서만 본다.
- 같은 시리즈는 가장 최근에 추가된 1권만 대표로 보여준다 (코어 "신규 추가 도서"와 같은 규칙).
- 속도: 카테고리별 최신 목록을 모든 사용자가 같이 쓰는 캐시에 두고, 스캔으로 바뀐 카테고리만
  뒤에서 묶어서 다시 계산한다(먼저 보여주고 나중에 갱신). 권한·등급·개인 설정은 응답 직전에 거른다.

계약: docs/guide_plugins.md §5-1 home_widget(+dashboard.html/css/js), §6 run_context_menu_action(위젯↔서버 RPC).
"""
import hashlib
import html
import json
import re
import threading
import time
from collections import OrderedDict

from plugins.metadata.base import BaseMetadataProvider

try:  # 요청 밖(백그라운드 후크 등)에서 불려도 죽지 않게
    from flask import session as _flask_session
except Exception:  # pragma: no cover
    _flask_session = None

PLUGIN_ID = "group_new_books"
UNGROUPED_KEY = "__ungrouped__"
UNGROUPED_NAMES = {"미분류", "ungrouped", "기타"}
COUNT_CAP = 5000            # 요약 바: 카테고리당 최근 7일 최대 N행만 센다 (넘으면 "5,000+")
SCAN_WINDOW = 1000          # 그룹당 최근 N권 안에서 시리즈 대표를 고른다 (코어와 같은 기본값)
ROW_ORDERS = {"manual": "설정한 순서", "recent": "새 책이 최근에 들어온 줄부터"}
MAX_CAP = 1000              # 그룹당 최대 권수 상한 (홈 로딩 속도 보호)
ZERO_CAP = 300              # 이전 버전에서 "0 = 제한 없음"으로 저장해 둔 값은 이 상한으로 바꿔 읽는다
DEFAULT_DAYS = 7            # 기간 기준의 기본값 (코어 NEW 배지 기간과 같음)
CAT_PREFIX = "c:"           # 그룹에 속하지 않은 카테고리 하나를 한 줄로 쓰는 키
IN_CHUNK = 500              # SQLite 변수 개수 제한(오래된 버전 999개)을 피하려고 IN 목록을 나눈다
STRUCT_TTL = 60             # 그룹·카테고리 구조 캐시 (초)
LIB_TTL = 86400             # 카테고리별 목록 보관 시간 - 갱신 판단은 CACHE_TTL/스캔 표시로 따로 한다
MEM_TTL = 60                # 프로세스 메모리 캐시 (Redis가 없어도 동작하게)
FAIL_ALERT = 3              # 연속 실패 횟수가 이만큼이면 관리자 알림 카드
FAST_INDEX = "idx_books_library_created"   # BookOasis 3.2.4+ books(library_id, created_at)
FAST_FIRST = 3              # 인덱스가 있으면 먼저 대표 수의 3배만 읽고, 모자라면 창 전체를 읽는다
INDEX_TARGETS = ("general", "adult")       # 인덱스를 만들 DB - 코드에 고정 (요청 값으로 바꿀 수 없음)
CORE_INDEX_VERSION = (3, 2, 4)             # 코어가 같은 인덱스를 만드는 버전 - 이상이면 제거 버튼을 숨긴다
INDEX_RETRIES = 5                          # 잠금 충돌 시 다시 시도 횟수
INDEX_RETRY_GAP = 3                        # 다시 시도 간격(초)
INDEX_JOB_MAX = 900                        # 작업 표시가 이보다 오래 남아 있으면 끝난 것으로 본다(프로세스 재시작 대비)
# MariaDB 전용 고정 SQL - NOWAIT(기다리지 않음) + 마무리 대기 2초 + 온라인 전용
INDEX_CREATE_SQL = ("SET STATEMENT lock_wait_timeout=2 FOR "
                    "CREATE INDEX IF NOT EXISTS idx_books_library_created ON books (library_id, created_at) "
                    "NOWAIT ALGORITHM=INPLACE LOCK=NONE")
INDEX_DROP_SQL = ("SET STATEMENT lock_wait_timeout=2 FOR "
                  "ALTER TABLE books NOWAIT DROP INDEX IF EXISTS idx_books_library_created, "
                  "ALGORITHM=INPLACE, LOCK=NONE")


def _chunks(seq, n=IN_CHUNK):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]
READ_PERCENT = 95           # 코어 BOOK_COMPLETE_PERCENT 기본값


# 코어 ContentRatingService를 불러오지 못할 때만 쓰는 보수적 등급 판정.
# 코어와 같은 원칙: 비어 있으면 전체이용가, 모르는 값은 최고 등급(20)으로 취급해 낮게 보지 않는다.
_FALLBACK_LV = {
    "everyone": 0, "일반": 0, "전체이용가": 0, "all": 0, "g": 0,
    "ma15+": 15, "15세": 15, "15": 15, "teen": 15,
    "m": 18, "18세": 18, "18": 18, "mature": 18, "r18": 19, "r18+": 19, "성인망가": 19, "adult manga": 19,
    "adult only": 20, "x18+": 20,
}


def _fallback_level(books_lv, genre=None, tags=None, adult_keywords=None):
    if not books_lv:
        return 0
    return _FALLBACK_LV.get(str(books_lv).strip().lower(), 20)


class _MemCache:
    """프로세스 안 짧은 캐시. Redis가 없거나 느릴 때도 홈이 매번 DB를 치지 않게 한다."""

    def __init__(self):
        self._data = {}
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            hit = self._data.get(key)
            if not hit:
                return None
            if hit[0] < time.time():
                self._data.pop(key, None)
                return None
            return hit[1]

    def set(self, key, value, ttl):
        with self._lock:
            if len(self._data) > 5000:  # 넘치면 만료된 것부터 정리
                now = time.time()
                self._data = {k: v for k, v in self._data.items() if v[0] >= now}
            self._data[key] = (time.time() + max(1, int(ttl or MEM_TTL)), value)

    def delete(self, key):
        with self._lock:
            self._data.pop(key, None)


_MEM = _MemCache()
_LOCK = threading.Lock()

# 표지 미리보기: 책 정보 짧은 캐시(개수 제한) + 사용자별 요청 속도 제한
PREVIEW_TTL = 600
PREVIEW_MAX = 2000
PREVIEW_RATE = (40, 20)      # 20초에 40번까지
PREVIEW_SUMMARY = 240        # 줄거리 앞부분만
_PREVIEW = OrderedDict()
_PREVIEW_LOCK = threading.Lock()
_RATE = {}
_TAG_RE = re.compile(r"<[^>]+>")
_BLOCK_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1\s*>", re.I | re.S)
_SPACE_RE = re.compile(r"\s+")


def _preview_get(key):
    with _PREVIEW_LOCK:
        hit = _PREVIEW.get(key)
        if not hit or hit[0] < time.time():
            _PREVIEW.pop(key, None)
            return None
        _PREVIEW.move_to_end(key)
        return hit[1]


def _preview_set(key, value):
    with _PREVIEW_LOCK:
        _PREVIEW[key] = (time.time() + PREVIEW_TTL, value)
        _PREVIEW.move_to_end(key)
        while len(_PREVIEW) > PREVIEW_MAX:
            _PREVIEW.popitem(last=False)


def _rate_ok(user_id):
    limit, window = PREVIEW_RATE
    now = time.time()
    with _PREVIEW_LOCK:
        if len(_RATE) > 5000:
            for k in [k for k, v in _RATE.items() if not v or v[-1] < now - window]:
                _RATE.pop(k, None)
        hits = [t for t in _RATE.get(user_id, []) if t > now - window]
        if len(hits) >= limit:
            _RATE[user_id] = hits
            return False
        hits.append(now)
        _RATE[user_id] = hits
        return True


def _plain(text, limit):
    """줄거리 등: 태그·엔티티를 걷어낸 짧은 평문 (화면에는 textContent로만 넣는다)."""
    if not text:
        return ""
    s = _SPACE_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", _BLOCK_RE.sub(" ", str(text))))).strip()
    return s if len(s) <= limit else s[:limit].rstrip() + "…"
_RUNNING = {}

STYLES = {
    "row": "기본 줄",
    "coverflow": "커버플로우",
    "hero": "히어로 + 줄",
    "shelf": "책장 선반",
    "rank": "순위형",
    "book3d": "3D 책",
    "timeline": "날짜별 타임라인",
    "bento": "모자이크",
}
LAYOUTS = {
    "rows": "그룹별 줄 (세로로 나열)",
    "tabs": "그룹 탭 (한 줄에서 전환)",
    "cards": "그룹 카드 그리드 (눌러서 펼침)",
}


def _to_int(value, default, lo=None, hi=None):
    try:
        v = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if lo is not None and v < lo:
        v = lo
    if hi is not None and v > hi:
        v = hi
    return v


def _to_bool(value, default=False):
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("1", "true", "yes", "on", "y")


def _split_names(value):
    if not value:
        return []
    raw = str(value).replace("\n", ",").replace(";", ",")
    return [n.strip() for n in raw.split(",") if n.strip()]


def _norm(name):
    return "".join(str(name or "").split()).lower()


def _row(r, key, idx=0):
    if isinstance(r, dict):
        return r.get(key)
    try:
        return r[key]
    except Exception:
        return r[idx]


def _json_list(value):
    if isinstance(value, list):
        return value
    if not value:
        return None
    try:
        data = json.loads(value)
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, list) else None


def _hash(obj):
    return hashlib.md5(json.dumps(obj, sort_keys=True, ensure_ascii=False, default=str).encode()).hexdigest()[:10]


class GroupNewBooksMetadataProvider(BaseMetadataProvider):
    # 코어 설치/업데이트 검사가 파일 내용에서 id = "..." 문자열을 직접 찾으므로 반드시 리터럴로 둔다
    id = "group_new_books"
    name = "그룹별 신규 추가 도서"
    is_searchable = False

    # settings.html이 있어서 이 스키마로 폼이 그려지지는 않는다 - 기본값 정의 용도
    config_schema = [
        {"key": "LAYOUT", "label": "배치", "type": "select", "default": "rows",
         "options": [{"value": k, "label": v} for k, v in LAYOUTS.items()]},
        {"key": "ROW_ORDER", "label": "줄 순서", "type": "select", "default": "manual",
         "options": [{"value": k, "label": v} for k, v in ROW_ORDERS.items()]},
        {"key": "DEFAULT_STYLE", "label": "기본 스타일", "type": "select", "default": "row",
         "options": [{"value": k, "label": v} for k, v in STYLES.items()]},
        {"key": "GROUP_LAYOUT", "label": "그룹 표시/순서/스타일(JSON)", "type": "text", "default": ""},
        {"key": "CATEGORY_EXCLUDE", "label": "그룹 줄에서 뺄 카테고리 ID(JSON)", "type": "text", "default": ""},
        {"key": "NEW_GROUPS_SHOW", "label": "새로 만든 그룹·카테고리 자동 표시", "type": "checkbox", "default": True},
        {"key": "LIMIT_MODE", "label": "표시 기준", "type": "select", "default": "days",
         "options": [{"value": "days", "label": "기간 (최근 N일)"}, {"value": "count", "label": "권수"}]},
        {"key": "GROUPS", "label": "(이전 방식) 표시할 그룹", "type": "text", "default": ""},
        {"key": "EXCLUDE_GROUPS", "label": "(이전 방식) 제외할 그룹", "type": "text", "default": ""},
        {"key": "INCLUDE_UNGROUPED", "label": "(이전 방식) 미분류 표시", "type": "checkbox", "default": False},
        {"key": "RECENT_DAYS", "label": "기간(일)", "type": "number", "default": DEFAULT_DAYS},
        {"key": "PER_GROUP_LIMIT", "label": "그룹당 최대 권수", "type": "number", "default": 100},
        {"key": "HIDE_EMPTY", "label": "빈 그룹 숨기기", "type": "checkbox", "default": True},
        {"key": "TITLE_FORMAT", "label": "줄 제목 형식", "type": "text", "default": "{group} 신규 추가 도서"},
        {"key": "SHOW_RECENT_BADGE", "label": "NEW / +N권 배지", "type": "checkbox", "default": True},
        {"key": "BADGE_DAYS", "label": "배지 기준 기간(일)", "type": "number", "default": 7},
        {"key": "SHOW_PROGRESS", "label": "읽기 진행 막대", "type": "checkbox", "default": True},
        {"key": "HIDE_READ", "label": "다 읽은 책 숨기기(기본값)", "type": "checkbox", "default": False},
        {"key": "ALLOW_USER_PREFS", "label": "사용자별 '내 홈 설정' 허용", "type": "checkbox", "default": True},
        {"key": "SUMMARY_BAR", "label": "맨 위 요약 바 (24시간·7일 추가 권수)", "type": "checkbox", "default": True},
        {"key": "HOVER_PREVIEW", "label": "표지에 마우스를 올리면 간단 정보", "type": "checkbox", "default": True},
        {"key": "ROW_FILTERS", "label": "줄 제목 옆 도서 종류 칩", "type": "checkbox", "default": True},
        {"key": "DAILY_PICK", "label": "오늘의 한 권", "type": "checkbox", "default": True},
        {"key": "RATING_FILTER", "label": "내 등급보다 높은 책은 홈에서 숨기기", "type": "checkbox", "default": True},
        {"key": "CACHE_TTL", "label": "자동 갱신 간격(초)", "type": "number", "default": 300},
        {"key": "REFRESH_DELAY", "label": "스캔 변경 묶음 간격(초)", "type": "number", "default": 30},
        {"key": "AUTO_REFRESH", "label": "열린 홈 자동 새로고침(초)", "type": "number", "default": 120},
    ]

    home_widget = {
        "title": "그룹별 신규 추가 도서",
        "subtitle": "사이드바 그룹마다 최근 추가된 도서",
        "icon": "fa-solid fa-layer-group",
        "order": 35,          # 코어 '신규 추가 도서'(30) 바로 뒤
        "limit": 20,
        "sessions": "all",
        "layout": "full",
        "frame": "none",      # 가이드 §5-1 '테두리 (frame, BookOasis 2.9.4+)' - 코어 제목줄 없이 내용만 표시
    }

    # 환경설정 → 플러그인 설정의 "업데이트" 버튼: GitHub의 VERSION이 더 높을 때만 아래 파일들을 받아 교체한다
    update_manifest = {
        "enabled": True,
        "provider": "github-raw",
        "raw_base_url": "https://raw.githubusercontent.com/betty2859/bookoasis-group-new-books/main",
        "files": [
            "group_new_books.py", "__init__.py", "VERSION", "README.md",
            "dashboard.html", "dashboard.css", "dashboard.js",
            "settings.html", "settings.css", "settings.js",
        ],
        "version_file": "VERSION",
        "version_key": "plugin version",
        "show_sample_update_button": True,
    }

    # ================================================================ 필수 계약
    def search(self, db_type, query):
        return []

    def apply(self, db_type, book_id, item_data):
        return False, "그룹별 신규 추가 도서 플러그인은 메타데이터 적용을 지원하지 않습니다."

    def get_context_menu_items(self, db_type, context):
        return []  # 코어 도서 메뉴에는 아무것도 추가하지 않는다 (액션 API만 위젯 RPC로 사용)

    # ================================================================ 스캔 후크: 바뀐 카테고리 표시만 (가볍게)
    def on_scan_new_books_detected(self, db_type, payload):
        """스캐너가 새 책을 찾을 때마다 불린다. 여기서는 DB를 다시 읽지 않고
        '이 카테고리가 바뀌었다'는 표시만 남긴다. 실제 재계산은 홈 요청 때 묶어서(REFRESH_DELAY)
        뒤에서 한 번만 한다 - 스캔이 계속 돌아도 DB 부하가 스캔 횟수만큼 늘지 않는다."""
        db_type = db_type or "general"
        payload = payload if isinstance(payload, dict) else {}
        lib_id = payload.get("library_id")
        self._mark_dirty(db_type, [lib_id] if lib_id not in (None, "") else ["*"])
        return {"success": True, "message": "group_new_books: marked dirty"}

    # ================================================================ 위젯 ↔ 서버 RPC
    def run_context_menu_action(self, db_type, action_id, context):
        db_type = db_type or "general"
        user_id, role = self._current_user()
        context = context if isinstance(context, dict) else {}
        if user_id is None:
            return {"success": False, "error": "로그인이 필요합니다."}

        if action_id == "gnb.prefs.save":
            cfg = self._config(db_type)
            if not _to_bool(cfg.get("ALLOW_USER_PREFS"), True):
                return {"success": False, "error": "관리자가 개인 설정을 꺼 두었습니다."}
            prefs = self._clean_prefs(context.get("prefs"))
            self._save_prefs(db_type, user_id, prefs)
            return {"success": True, "prefs": prefs}

        if action_id == "gnb.prefs.reset":
            self._save_prefs(db_type, user_id, {})
            return {"success": True, "prefs": {}}

        if action_id == "gnb.preview":
            return self._preview(db_type, user_id, role, context)

        if action_id == "gnb.admin.load":
            if role != "admin":
                return {"success": False, "error": "관리자만 사용할 수 있습니다."}
            struct = self._structure(db_type)
            groups, libs = struct["groups"], struct["libs"]
            group_ids = {g["id"] for g in groups}
            counts = {}
            for l in libs:
                key = str(l["group_id"]) if l["group_id"] in group_ids else UNGROUPED_KEY
                counts[key] = counts.get(key, 0) + 1
            available = [dict(u, categories=counts.get(u["key"], 0) if u["kind"] == "group" else 1)
                         for u in self._units(groups, libs)]
            available.append({"key": UNGROUPED_KEY, "name": "미분류 (그룹 없는 카테고리 묶음)", "color": "",
                              "kind": "ungrouped", "categories": counts.get(UNGROUPED_KEY, 0)})
            return {"success": True, "db_type": db_type, "groups": available,
                    "config": self._config(db_type), "styles": STYLES, "layouts": LAYOUTS,
                    "status": self._status_view(db_type, struct)}

        if action_id in ("gnb.admin.index_status", "gnb.admin.index_create", "gnb.admin.index_drop"):
            if role != "admin":
                return {"success": False, "error": "관리자만 사용할 수 있습니다."}
            if action_id == "gnb.admin.index_status":
                return {"success": True, "index": self._index_status()}
            # 화면에서 확인을 받은 요청만 실행 (실수·다른 경로 호출 방지)
            if action_id == "gnb.admin.index_create":
                if context.get("confirm") != "CREATE_INDEX":
                    return {"success": False, "error": "확인이 필요합니다."}
                return self._start_index_job("create", user_id)
            if context.get("confirm") != "DROP_INDEX":
                return {"success": False, "error": "확인이 필요합니다."}
            return self._start_index_job("drop", user_id)

        if action_id == "gnb.admin.refresh":  # 설정 화면 "지금 갱신"
            if role != "admin":
                return {"success": False, "error": "관리자만 사용할 수 있습니다."}
            started = time.time()
            self._cdel(f"struct:{db_type}")
            struct = self._structure(db_type)
            cfg = self._config(db_type)
            n = self._build_libraries(db_type, [l["id"] for l in struct["libs"]], cfg, record_status=True)
            return {"success": True, "rebuilt": n, "elapsed": round(time.time() - started, 2),
                    "status": self._status_view(db_type, struct)}

        return {"success": False, "error": f"알 수 없는 동작입니다: {action_id}"}

    # ================================================================ 표지 미리보기 (마우스 올리기)
    def _preview(self, db_type, user_id, role, context):
        """책 한 권의 저자·출판사·장르·줄거리 앞부분. 홈 목록과 같은 기준으로 막는다:
        삭제된 책, 권한 없는 카테고리, 내 등급보다 높은 책은 '볼 수 없음'으로 같은 답 (있는지 여부도 흘리지 않음)."""
        if db_type not in ("general", "adult"):
            return {"success": False, "error": "지원하지 않는 보관함입니다."}
        cfg = self._config(db_type)
        if not (_to_bool(cfg.get("HOVER_PREVIEW"), True) or _to_bool(cfg.get("DAILY_PICK"), True)):
            return {"success": False, "error": "미리보기가 꺼져 있습니다."}
        try:
            book_id = int(context.get("book_id"))
        except (TypeError, ValueError):
            return {"success": False, "error": "잘못된 요청입니다."}
        if book_id <= 0:
            return {"success": False, "error": "잘못된 요청입니다."}
        if not _rate_ok(f"{user_id}:{role}"):
            return {"success": False, "error": "잠시 후 다시 시도해 주세요.", "rate_limited": True}

        denied = {"success": False, "error": "볼 수 없는 도서입니다."}
        key = f"{db_type}:{book_id}"
        info = _preview_get(key)
        if info is None:
            gw = self.get_db_gateway(db_type)
            row = None
            for cols in ("id, library_id, author, publisher, summary, genre, books_lv, tags",
                         "id, library_id, genre, books_lv, tags"):  # 오래된 스키마 대비
                try:
                    rows = gw.fetch_all(
                        f"SELECT {cols} FROM books WHERE id = ? AND COALESCE(is_deleted, 0) = 0", (book_id,)) or []
                    row = rows[0] if rows else None
                    break
                except Exception as e:
                    print(f"[group_new_books] preview query fallback: {e}")
            if row is None:
                return denied
            level = None
            try:
                from services.content_rating_service import ContentRatingService
                level = ContentRatingService.compute_effective_level(
                    _row(row, "books_lv"), _row(row, "genre"), _row(row, "tags"),
                    ContentRatingService.get_adult_keywords())
            except Exception:
                level = _fallback_level(_row(row, "books_lv"), _row(row, "genre"), _row(row, "tags"), None)
            info = {
                "library_id": _row(row, "library_id"),
                "level": level,
                "author": _plain(_row(row, "author"), 120),
                "publisher": _plain(_row(row, "publisher"), 80),
                "genre": _plain(_row(row, "genre"), 80),
                "summary": _plain(_row(row, "summary"), PREVIEW_SUMMARY),
            }
            _preview_set(key, info)

        if role != "admin":
            gw = self.get_db_gateway(db_type)
            try:
                ok = gw.fetch_all(
                    "SELECT 1 AS ok FROM user_category_permissions WHERE user_id = ? AND library_id = ? AND has_access = 1",
                    (user_id, info["library_id"])) or []
            except Exception:
                ok = []
            if not ok:
                return denied
            # 줄거리는 표지보다 많은 정보라, 목록 등급 필터 설정과 상관없이 항상 등급을 지킨다
            max_level = self._user_rating_max(role)
            if max_level is not None and info.get("level") is not None and int(info["level"]) > max_level:
                return denied
        return {"success": True, "book_id": book_id, "author": info["author"], "publisher": info["publisher"],
                "genre": info["genre"], "summary": info["summary"]}

    # ================================================================ 빠른 조회 인덱스 만들기 (관리자 버튼)
    # 안전 원칙
    # - 관리자만, 화면에서 확인을 받은 요청만(confirm 토큰). 대상 DB(일반·성인)와 SQL은 코드에 고정 - 외부 입력을 SQL에 넣지 않는다.
    # - MariaDB 10.3+만. SQLite는 만드는 동안 쓰기가 멈춰 스캔 저장 오류가 날 수 있어 만들지 않는다.
    # - NOWAIT: 다른 작업이 테이블을 잡고 있으면 기다리지 않고 바로 포기한다(뒤에 오는 조회가 줄 서지 않게).
    # - SET STATEMENT lock_wait_timeout=2: 마무리 단계에서도 최대 2초만 기다린다(이 문장에만 적용, 연결 설정은 그대로).
    # - ALGORITHM=INPLACE, LOCK=NONE: 온라인(읽기·쓰기 계속)으로만 만든다. 불가능하면 실행하지 않고 오류.
    # - 뒤에서 한 번에 하나만 실행, 잠금 충돌이면 몇 번 쉬었다 다시 시도.
    # - 제거는 이 플러그인이 만든 인덱스이고 코어가 3.2.4 미만일 때만 (코어가 쓰는 인덱스를 지우지 않게).
    def _index_marker_key(self, db_type):
        return f"PLUGIN_DATA_{PLUGIN_ID}_INDEX_{db_type}"

    def _index_marker(self, db_type):
        try:
            row = self.get_db_gateway("general").get_setting(self._index_marker_key(db_type), None)
            return json.loads(row["value"]) if row and row.get("value") else None
        except Exception:
            return None

    def _set_index_marker(self, db_type, value):
        self.get_db_gateway("general").set_setting(
            self._index_marker_key(db_type), json.dumps(value, ensure_ascii=False) if value else "")

    @staticmethod
    def _engine_info(gw):
        """('mariadb', '10.11.4-MariaDB') / ('mysql', '8.0.x') / ('sqlite', '3.x') / (None, '')"""
        if getattr(gw, "_engine", None) == "sqlite":  # 코어 게이트웨이가 아는 경우 쿼리 없이
            try:
                rows = gw.fetch_all("SELECT sqlite_version() AS v")
                return "sqlite", str(_row(rows[0], "v", 0)) if rows else ""
            except Exception:
                return "sqlite", ""
        try:
            rows = gw.fetch_all("SELECT VERSION() AS v")
            ver = str(_row(rows[0], "v", 0)) if rows else ""
            return ("mariadb" if "mariadb" in ver.lower() else "mysql"), ver
        except Exception:
            pass
        try:
            rows = gw.fetch_all("SELECT sqlite_version() AS v")
            return "sqlite", str(_row(rows[0], "v", 0)) if rows else ""
        except Exception:
            return None, ""

    @staticmethod
    def _version_tuple(text):
        nums = []
        for part in str(text or "").replace("-", ".").split("."):
            if part.isdigit():
                nums.append(int(part))
            elif nums:
                break
            if len(nums) == 3:
                break
        return tuple(nums) if nums else None

    @classmethod
    def _core_version(cls):
        """BookOasis 앱 루트의 VERSION("dashboard") - 읽기만 한다."""
        import os
        here = os.path.dirname(os.path.abspath(__file__))
        for path in (os.path.join(os.getcwd(), "VERSION"),
                     os.path.normpath(os.path.join(here, "..", "..", "..", "VERSION"))):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    for line in f:
                        key, sep, value = line.strip().partition(":")
                        if sep and key.strip().strip('"') == "dashboard":
                            return cls._version_tuple(value.strip().strip(",").strip('"'))
            except Exception:
                continue
        return None

    def _books_table_rows(self, gw, engine):
        """books 테이블이 있는지와 대략적인 권수 (MariaDB 통계값, 전체 COUNT를 하지 않는다)."""
        if engine in ("mariadb", "mysql"):
            rows = gw.fetch_all(
                "SELECT table_rows FROM information_schema.tables "
                "WHERE table_schema = DATABASE() AND table_name = 'books'")
            return (True, int(_row(rows[0], "table_rows", 0) or 0)) if rows else (False, 0)
        return True, None

    def _index_status(self):
        targets, engine, engine_ver = [], None, ""
        for db in INDEX_TARGETS:
            item = {"db": db, "label": {"general": "일반 도서", "adult": "성인 도서"}[db]}
            try:
                gw = self.get_db_gateway(db)
                if engine is None:
                    engine, engine_ver = self._engine_info(gw)
                exists_table, rows = self._books_table_rows(gw, engine)
                item.update(table=exists_table, rows=rows, exists=self._has_fast_index(gw, db) if exists_table else False)
                try:
                    sc = gw.fetch_all("SELECT COUNT(*) AS n FROM libraries WHERE scan_status = 'scanning'")
                    item["scanning"] = int(_row(sc[0], "n", 0) or 0) if sc else 0
                except Exception:
                    item["scanning"] = None
            except Exception as e:
                item.update(table=False, exists=False, error=str(e)[:200])
            item["created_by_plugin"] = bool(self._index_marker(db))
            targets.append(item)

        core = self._core_version()
        ver = self._version_tuple(engine_ver)
        reason = ""
        missing = [t for t in targets if t.get("table") and not t.get("exists")]
        core_managed = core is not None and core >= CORE_INDEX_VERSION
        if not missing:
            pass
        elif engine == "sqlite":
            reason = ("SQLite는 인덱스를 만드는 동안 쓰기가 멈춰 스캔 저장 오류가 날 수 있어 여기서는 만들지 않습니다. "
                      "BookOasis 3.2.4 이상에서는 서버를 다시 시작하면 코어가 자동으로 만듭니다.")
        elif engine == "mysql":
            reason = "MySQL은 지원하지 않습니다(MariaDB 10.3 이상 전용)."
        elif engine != "mariadb":
            reason = "DB 종류를 확인하지 못했습니다."
        elif not ver or ver < (10, 3):
            reason = f"MariaDB 10.3 이상이 필요합니다(현재 {engine_ver})."
        can_create = not reason and bool(missing)
        if not missing:
            reason = ("필요한 인덱스가 이미 있습니다" +
                      (" (BookOasis 3.2.4부터 코어가 직접 관리합니다)." if core_managed else "."))
        elif can_create and core_managed:
            reason = ("코어가 시작할 때 만들지 못한 것 같습니다. 서버를 다시 시작하거나 아래 버튼으로 만들 수 있습니다 "
                      "(같은 이름이라 코어와 겹치지 않습니다).")
        can_drop = (engine == "mariadb" and core is not None and core < CORE_INDEX_VERSION
                    and any(t.get("exists") and t.get("created_by_plugin") for t in targets))
        job = self._cget("indexjob") or {}
        if job.get("running") and time.time() - float(job.get("started") or 0) > INDEX_JOB_MAX:
            job["running"] = False  # 프로세스가 죽어 남은 표시
        return {
            "engine": engine, "engine_version": engine_ver,
            "core_version": ".".join(str(x) for x in core) if core else None,
            "targets": targets, "can_create": can_create and not job.get("running"),
            "can_drop": can_drop and not job.get("running"), "reason": reason, "job": job,
        }

    def _start_index_job(self, mode, user_id):
        """mode: 'create' | 'drop'. 뒤에서 실행하고 바로 돌아온다 (요청 시간 초과 방지)."""
        status = self._index_status()
        if mode == "create" and not status["can_create"]:
            return {"success": False, "error": status["reason"] or "지금은 만들 수 없습니다.", "index": status}
        if mode == "drop" and not status["can_drop"]:
            return {"success": False, "error": "제거할 수 있는 인덱스가 없습니다(이 플러그인이 만들었고 코어가 3.2.4 미만일 때만 제거).",
                    "index": status}
        with _LOCK:
            job = self._cget("indexjob") or {}
            if job.get("running") and time.time() - float(job.get("started") or 0) < INDEX_JOB_MAX:
                return {"success": False, "error": "이미 진행 중입니다.", "index": status}
            job = {"running": True, "mode": mode, "started": time.time(), "by": user_id, "results": []}
            self._cset("indexjob", job, 86400)

        if mode == "create":
            todo = [t["db"] for t in status["targets"] if t.get("table") and not t.get("exists")]
        else:
            todo = [t["db"] for t in status["targets"] if t.get("exists") and t.get("created_by_plugin")]

        def worker():
            results = []
            for db in todo:
                results.append(self._run_index_ddl(db, mode, user_id))
                job_now = dict(job, results=results)
                self._cset("indexjob", job_now, 86400)
            done = dict(job, running=False, finished=time.time(), results=results)
            self._cset("indexjob", done, 86400)

        threading.Thread(target=worker, name="gnb-index-job", daemon=True).start()
        return {"success": True, "started": True, "targets": todo}

    def _run_index_ddl(self, db, mode, user_id):
        sql = INDEX_CREATE_SQL if mode == "create" else INDEX_DROP_SQL
        started = time.time()
        gw = self.get_db_gateway(db)
        last_error = ""
        for attempt in range(1, INDEX_RETRIES + 1):
            try:
                gw.execute(sql)
                exists = self._has_fast_index(gw, db)
                ok = exists if mode == "create" else not exists
                if not ok:
                    raise RuntimeError("실행 후 확인 결과가 다릅니다")
                if mode == "create":
                    self._set_index_marker(db, {"created_at": time.time(), "by": user_id})
                else:
                    self._set_index_marker(db, None)
                self._cdel(f"struct:{db}")  # 빠른 조회 사용 여부를 바로 다시 판단
                print(f"[group_new_books] index {mode} ok ({db}) in {time.time() - started:.2f}s, attempt {attempt}")
                return {"db": db, "ok": True, "elapsed": round(time.time() - started, 2), "attempts": attempt}
            except Exception as e:
                last_error = str(e)[:300]
                busy = "1205" in last_error or "lock wait" in last_error.lower() or "nowait" in last_error.lower()
                print(f"[group_new_books] index {mode} attempt {attempt} failed ({db}): {last_error}")
                if not busy:
                    break  # 잠금 충돌이 아닌 오류는 다시 시도하지 않는다
                time.sleep(INDEX_RETRY_GAP)
        return {"db": db, "ok": False, "elapsed": round(time.time() - started, 2), "error": last_error,
                "busy": "1205" in last_error or "lock wait" in last_error.lower()}

    # ================================================================ 홈 위젯 데이터
    def get_dashboard_data(self, db_type, limit=20):
        """1) 구조(그룹/카테고리)와 카테고리별 최신 목록은 모든 사용자가 같이 쓰는 캐시에서 읽는다.
        2) 오래됐거나 스캔으로 바뀐 카테고리는 이전 목록을 그대로 보여 주고 뒤에서 한 번만 다시 계산한다.
        3) 권한/등급/개인 설정/즐겨찾기/진행률/삭제 여부는 응답 직전에 사용자마다 거른다
           (사용자별 결과는 캐시에 넣지 않는다 - 공유 캐시로 권한이 새지 않게)."""
        db_type = db_type or "general"
        user_id, role = self._current_user()
        if user_id is None and role != "admin":
            return {"success": True, "items": []}

        cfg = self._config(db_type)
        allow_prefs = _to_bool(cfg.get("ALLOW_USER_PREFS"), True)
        prefs = self._load_prefs(db_type, user_id) if (allow_prefs and user_id is not None) else {}
        per_group, _since, limit_mode, recent_days = self._limits(cfg, limit)

        struct = self._structure(db_type)
        groups, libs = struct["groups"], struct["libs"]
        group_ids = {g["id"] for g in groups}

        allowed = None
        if role != "admin":
            gw = self.get_db_gateway(db_type)
            rows = gw.fetch_all(
                "SELECT library_id FROM user_category_permissions WHERE user_id = ? AND has_access = 1",
                (user_id,)) or []
            allowed = {_row(r, "library_id", 0) for r in rows}

        cat_excluded = {str(x) for x in (_json_list(cfg.get("CATEGORY_EXCLUDE")) or [])}
        libs_by_unit = {}
        for l in libs:
            if allowed is not None and l["id"] not in allowed:
                continue
            info = {"id": l["id"], "name": l["name"]}
            libs_by_unit.setdefault(CAT_PREFIX + str(l["id"]), []).append(info)
            if str(l["id"]) in cat_excluded:
                continue
            libs_by_unit.setdefault(str(l["group_id"]) if l["group_id"] in group_ids else UNGROUPED_KEY, []).append(info)

        admin_sel = self._admin_selection(self._units(groups, libs), cfg)
        selection = self._apply_prefs(admin_sel, prefs)

        # 필요한 카테고리 목록 (공유 캐시 / 없으면 지금 계산 / 오래됐으면 뒤에서 갱신)
        needed = sorted({l["id"] for sel in selection for l in (libs_by_unit.get(sel["key"]) or [])})
        lists, refreshing, oldest, counts = self._library_lists(db_type, needed, cfg)

        title_fmt = str(cfg.get("TITLE_FORMAT") or "{group} 신규 추가 도서")
        fetch_n = min(per_group * 2, MAX_CAP * 2)
        group_items = []
        for sel in selection:
            libs_in = libs_by_unit.get(sel["key"]) or []
            merged = []
            for l in libs_in:
                merged.extend(lists.get(l["id"]) or [])
            merged.sort(key=lambda b: (str(b.get("created_at") or ""), b.get("id") or 0), reverse=True)
            try:
                title = title_fmt.format(group=sel["name"])
            except (KeyError, IndexError, ValueError):
                title = f"{sel['name']} 신규 추가 도서"
            group_items.append({
                "type": "group", "kind": sel.get("kind", "group"), "key": sel["key"],
                "group_name": sel["name"], "title": title, "color": sel["color"], "style": sel["style"],
                "libraries": libs_in,
                "books": [dict(b) for b in merged[:fetch_n]],  # 공유 캐시 원본을 건드리지 않게 복사
            })

        layout = prefs.get("layout") if prefs.get("layout") in LAYOUTS else (
            cfg.get("LAYOUT") if cfg.get("LAYOUT") in LAYOUTS else "rows")
        row_order = prefs.get("row_order") if prefs.get("row_order") in ROW_ORDERS else (
            cfg.get("ROW_ORDER") if cfg.get("ROW_ORDER") in ROW_ORDERS else "manual")
        meta = {
            "type": "meta",
            "db_type": db_type,
            "is_admin": role == "admin",
            "layout": layout,
            "row_order": row_order,
            "row_orders": ROW_ORDERS,
            "allow_prefs": allow_prefs and user_id is not None,
            "show_progress": _to_bool(cfg.get("SHOW_PROGRESS"), True),
            "per_group": per_group,
            "limit_mode": limit_mode,
            "recent_days": recent_days,
            "available": [{"key": s["key"], "name": s["name"], "style": s["style"]} for s in admin_sel],
            "prefs": prefs,
            "styles": STYLES,
            "layouts": LAYOUTS,
            "hide_empty": _to_bool(cfg.get("HIDE_EMPTY"), True),
            "auto_refresh": _to_int(cfg.get("AUTO_REFRESH"), 120, 0, 3600),
            "refreshing": bool(refreshing),
            "built_at": oldest,
        }
        features = {k: _to_bool(cfg.get(k), True) for k in ("SUMMARY_BAR", "HOVER_PREVIEW", "ROW_FILTERS", "DAILY_PICK")}
        meta["features"] = {"summary": features["SUMMARY_BAR"], "preview": features["HOVER_PREVIEW"] and db_type in ("general", "adult"),
                            "filters": features["ROW_FILTERS"], "pick": features["DAILY_PICK"]}
        if features["SUMMARY_BAR"]:
            max_level = self._user_rating_max(role) if _to_bool(cfg.get("RATING_FILTER"), True) else None
            meta["summary"] = self._summary_for(selection, libs_by_unit, counts, max_level)
        if features["DAILY_PICK"]:
            # 사용자·날짜마다 바뀌는 씨앗 (사용자 ID 자체는 보내지 않는다)
            meta["pick_seed"] = _hash([PLUGIN_ID, "pick", db_type, user_id, role, time.strftime("%Y-%m-%d")])
            meta["pick_day"] = time.strftime("%Y-%m-%d")
        items = [meta] + group_items
        self._apply_user_state(db_type, items, user_id, role, cfg, prefs, per_group)
        meta["sig"] = _hash([[g["key"], g["style"], [(b["id"], b.get("is_favorite"), b.get("progress"))
                                                        for b in g["books"]]] for g in items[1:]] +
                            [layout, row_order, meta.get("summary"), meta.get("pick_day"), meta.get("features")])
        return {"success": True, "items": items}

    # ================================================================ 공유 캐시 (메모리 + Redis)
    def _cget(self, key):
        hit = _MEM.get(key)
        if hit is not None:
            return hit
        try:
            raw = self.cache_get(key)
        except Exception:
            raw = None
        if raw is None:
            return None
        try:
            val = json.loads(raw)
        except (TypeError, ValueError):
            return None
        _MEM.set(key, val, MEM_TTL)
        return val

    def _cset(self, key, val, ttl):
        _MEM.set(key, val, min(ttl, MEM_TTL) if ttl else MEM_TTL)
        try:
            self.cache_set(key, json.dumps(val, ensure_ascii=False, default=str), ttl=ttl)
        except Exception:
            pass

    def _cdel(self, key):
        _MEM.delete(key)
        try:
            self.cache_delete(key)
        except Exception:
            pass

    def _structure(self, db_type):
        """그룹·카테고리 구조 (모든 사용자 공용, 1분)."""
        key = f"struct:{db_type}"
        cached = self._cget(key)
        if cached:
            return cached
        gw = self.get_db_gateway(db_type)
        groups = self._load_groups(gw)
        libs = []
        for r in self._load_libraries(gw):
            libs.append({"id": _row(r, "id", 0), "group_id": _row(r, "group_id", 1), "name": _row(r, "name", 2) or "",
                         "content_kind": _row(r, "content_kind", 3) or "", "color": _row(r, "color", 4) or ""})
        try:
            kinds = {_row(r, "code", 0): _row(r, "name", 1) for r in (gw.fetch_all("SELECT code, name FROM library_kinds") or [])}
        except Exception:
            kinds = {}
        labels = {}
        for l in libs:
            code = l["content_kind"]
            kind = kinds.get(code) or (code if code and code != "unspecified" else "미지정")
            labels[str(l["id"])] = f"{l['name']} · {kind}"
        struct = {"groups": groups, "libs": libs, "labels": labels,
                  "fast_index": self._has_fast_index(gw, db_type)}
        self._cset(key, struct, STRUCT_TTL)
        return struct

    @staticmethod
    def _has_fast_index(gw, db_type):
        """BookOasis 3.2.4+의 books(library_id, created_at) 인덱스가 있는지.
        있을 때만 '조금 읽고 모자라면 더 읽기'를 쓴다 - 없으면 읽을 때마다 카테고리 전체를 정렬해서 오히려 느려진다."""
        if db_type in ("audiobook", "video"):
            return False
        sqlite_q = ("SELECT name FROM sqlite_master WHERE type = 'index' AND name = ?", (FAST_INDEX,))
        maria_q = ("SELECT index_name FROM information_schema.statistics "
                   "WHERE table_schema = DATABASE() AND table_name = 'books' AND index_name = ?", (FAST_INDEX,))
        engine = getattr(gw, "_engine", None)  # 코어 게이트웨이가 알면 맞는 쿼리만 (오류 로그 방지)
        order = (sqlite_q,) if engine == "sqlite" else ((maria_q,) if engine in ("mariadb", "mysql") else (sqlite_q, maria_q))
        for sql, params in order:
            try:
                if gw.fetch_all(sql, params):
                    return True
            except Exception:
                continue
        return False

    # ---------------------------------------------------------------- 바뀐 카테고리 표시
    def _mark_dirty(self, db_type, lib_ids):
        key = f"dirty:{db_type}"
        now = time.time()
        with _LOCK:
            dirty = self._cget(key) or {}
            for lib in lib_ids:
                dirty[str(lib)] = now
            # 하루 넘은 표시는 정리
            dirty = {k: v for k, v in dirty.items() if now - float(v or 0) < 86400}
            self._cset(key, dirty, 86400)

    def _lib_sig(self, cfg):
        """카테고리 목록 내용에 영향을 주는 설정만 묶은 서명 - 바뀌면 새로 계산한다."""
        per_group, _since, mode, days = self._limits(cfg)
        return _hash([mode, days, per_group, _to_bool(cfg.get("SHOW_RECENT_BADGE"), True),
                      _to_int(cfg.get("BADGE_DAYS"), 7, 1, 365), _to_bool(cfg.get("SUMMARY_BAR"), True), 2])

    def _library_lists(self, db_type, lib_ids, cfg):
        """카테고리별 최신 목록을 돌려준다: {lib_id: [book, ...]}, 뒤에서 갱신 중인지, 가장 오래된 계산 시각.
        - 캐시에 없으면 지금 계산(처음 한 번)
        - CACHE_TTL(기본 300초)이 지났거나 스캔으로 바뀌었으면 이전 목록을 그대로 주고 뒤에서 다시 계산
        - CACHE_TTL = 0이면 캐시 없이 매번 계산"""
        ttl = _to_int(cfg.get("CACHE_TTL"), 300, 0, 86400)
        sig = self._lib_sig(cfg)
        if ttl == 0:
            fresh = self._query_libraries(db_type, lib_ids, cfg)
            return fresh, False, time.time(), self._query_counts(db_type, lib_ids, cfg)

        dirty = self._cget(f"dirty:{db_type}") or {}
        all_dirty = float(dirty.get("*") or 0)
        now = time.time()
        out, missing, stale = {}, [], []
        counts = {}
        oldest = None
        for lib in lib_ids:
            entry = self._cget(f"lib:{db_type}:{lib}:{sig}")
            if not entry:
                missing.append(lib)
                continue
            out[lib] = entry.get("books") or []
            if isinstance(entry.get("counts"), dict):
                counts[lib] = entry["counts"]
            built = float(entry.get("t") or 0)
            oldest = built if oldest is None else min(oldest, built)
            changed = max(all_dirty, float(dirty.get(str(lib)) or 0))
            if now - built > ttl or changed > built:
                stale.append(lib)
        if missing:  # 처음 보는 카테고리만 지금 계산 (나머지는 기다리지 않음)
            built_now = self._build_libraries(db_type, missing, cfg)
            for lib in missing:
                entry = self._cget(f"lib:{db_type}:{lib}:{sig}") or {}
                out[lib] = entry.get("books") or []
                if isinstance(entry.get("counts"), dict):
                    counts[lib] = entry["counts"]
            if built_now and oldest is None:
                oldest = now
        refreshing = False
        if stale:
            refreshing = self._schedule_refresh(db_type, stale, cfg)
        return out, refreshing, oldest, counts

    def _schedule_refresh(self, db_type, lib_ids, cfg):
        """뒤에서 한 번만 다시 계산한다. 같은 세션의 갱신이 돌고 있거나, 마지막 갱신 뒤
        REFRESH_DELAY(기본 30초)가 안 지났으면 건너뛴다(스캔이 몰려도 묶어서 처리)."""
        delay = _to_int(cfg.get("REFRESH_DELAY"), 30, 0, 3600)
        now = time.time()
        with _LOCK:
            if _RUNNING.get(db_type):
                return True
            status = self._cget(f"status:{db_type}") or {}
            if now - float(status.get("last_start") or 0) < delay:
                return False
            # 여러 워커(프로세스)가 동시에 돌리지 않게 Redis 표시도 남긴다
            if self._cget(f"building:{db_type}") and now - float(self._cget(f"building:{db_type}") or 0) < 120:
                return True
            _RUNNING[db_type] = True
            self._cset(f"building:{db_type}", now, 120)

        def worker():
            try:
                self._build_libraries(db_type, lib_ids, cfg, record_status=True)
            finally:
                with _LOCK:
                    _RUNNING[db_type] = False
                self._cdel(f"building:{db_type}")

        threading.Thread(target=worker, name=f"gnb-refresh-{db_type}", daemon=True).start()
        return True

    def _build_libraries(self, db_type, lib_ids, cfg, record_status=False):
        """카테고리 목록을 계산해 공유 캐시에 넣는다. 실패해도 이전 목록은 그대로 둔다."""
        sig = self._lib_sig(cfg)
        status_key = f"status:{db_type}"
        started = time.time()
        if record_status:
            st = self._cget(status_key) or {}
            st["last_start"] = started
            self._cset(status_key, st, 86400 * 7)
        try:
            lists = self._query_libraries(db_type, lib_ids, cfg)
            counts = self._query_counts(db_type, lib_ids, cfg)
            for lib, books in lists.items():
                # 저장 시각은 '조회를 시작한 시각' - 조회 중에 들어온 스캔 표시는 다음 갱신 대상으로 남는다
                entry = {"t": started, "books": books}
                if lib in counts:
                    entry["counts"] = counts[lib]
                self._cset(f"lib:{db_type}:{lib}:{sig}", entry, LIB_TTL)
        except Exception as e:
            print(f"[group_new_books] refresh failed ({db_type}): {e}")
            if record_status:
                st = self._cget(status_key) or {}
                st["fails"] = int(st.get("fails") or 0) + 1
                st["last_error"] = str(e)[:300]
                st["last_error_at"] = time.time()
                self._cset(status_key, st, 86400 * 7)
                if st["fails"] >= FAIL_ALERT:
                    self._report_failure(db_type, st)
            return 0
        if record_status:
            st = self._cget(status_key) or {}
            had_fail = int(st.get("fails") or 0) >= FAIL_ALERT
            st.update({"last_build": time.time(), "last_elapsed": round(time.time() - started, 2),
                       "fails": 0, "last_count": len(lists)})
            self._cset(status_key, st, 86400 * 7)
            if had_fail:
                try:
                    self.resolve_problem("refresh_failed", db_type=db_type)
                except Exception:
                    pass
        return len(lists)

    def _report_failure(self, db_type, st):
        try:  # report_problem은 BookOasis 2.8.4+ 선택 계약 - 없으면 로그만
            self.report_problem(
                "refresh_failed",
                title="그룹별 신규 추가 도서 목록을 갱신하지 못하고 있습니다",
                detail=f"{st.get('fails')}회 연속 실패 · 이전 목록을 계속 보여 줍니다 · 마지막 오류: {st.get('last_error')}",
                severity="warning", db_type=db_type)
        except Exception as e:
            print(f"[group_new_books] report_problem unavailable: {e}")

    def _status_view(self, db_type, struct=None):
        st = self._cget(f"status:{db_type}") or {}
        dirty = self._cget(f"dirty:{db_type}") or {}
        last_build = float(st.get("last_build") or 0)
        pending = [k for k, v in dirty.items() if float(v or 0) > last_build]
        return {
            "last_build": last_build or None,
            "last_elapsed": st.get("last_elapsed"),
            "last_count": st.get("last_count"),
            "fails": int(st.get("fails") or 0),
            "last_error": st.get("last_error"),
            "pending": len(pending),
            "building": bool(_RUNNING.get(db_type)),
            "redis": self._redis_ok(),
            "fast_index": bool((struct or self._structure(db_type)).get("fast_index")),
        }

    def _redis_ok(self):
        try:
            self.cache_set("ping", "1", ttl=30)
            return self.cache_get("ping") is not None
        except Exception:
            return False

    # ---------------------------------------------------------------- 카테고리별 조회
    def _query_libraries(self, db_type, lib_ids, cfg):
        """카테고리마다 최근 추가 순 시리즈 대표 목록. 카테고리 하나씩 짧은 쿼리로(인덱스 library_id 사용)."""
        per_group, since, _mode, days = self._limits(cfg)
        fetch_n = min(per_group * 2, MAX_CAP * 2)
        gw = self.get_db_gateway(db_type)
        if since:  # created_at은 DB 시계(SQLite는 UTC)로 기록되므로 기준 시각도 DB 시계로
            since = self._db_cutoff(gw, days) or since
        struct = self._structure(db_type)
        labels = struct.get("labels") or {}
        badge_days = _to_int(cfg.get("BADGE_DAYS"), 7, 1, 365)
        badge_cutoff = None
        if _to_bool(cfg.get("SHOW_RECENT_BADGE"), True):
            badge_cutoff = (self._db_cutoff(gw, badge_days) or
                            time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - badge_days * 86400)))
        adult_keywords = None
        level_fn = None
        if db_type in ("general", "adult"):
            try:
                from services.content_rating_service import ContentRatingService
                adult_keywords = ContentRatingService.get_adult_keywords()
                level_fn = ContentRatingService.compute_effective_level
            except Exception as e:  # 코어 버전에 따라 없을 수 있음 - 필터를 끄지 않고 보수적인 자체 판정으로
                print(f"[group_new_books] content rating service unavailable, using fallback: {e}")
                level_fn = _fallback_level
        out = {}
        for lib in lib_ids:
            books = self._recent_books(gw, db_type, lib, fetch_n, since, fast=struct.get("fast_index"))
            for b in books:
                b["category"] = labels.get(str(lib), "")
                if level_fn is not None:
                    b["lv"] = level_fn(b.pop("_books_lv", None), b.pop("_genre", None), b.pop("_tags", None), adult_keywords)
                else:
                    for k in ("_books_lv", "_genre", "_tags"):
                        b.pop(k, None)
            if books and badge_cutoff:
                self._annotate_badges(gw, db_type, books, badge_cutoff, badge_days)
            out[lib] = books
        return out

    def _query_counts(self, db_type, lib_ids, cfg):
        """요약 바용: 카테고리마다 최근 24시간 / 7일 추가 권수를 '등급별로' 센다 {lib: {"lv": {"15": [n24, n7]}, "cap": bool}}.
        - 사용자마다 볼 수 있는 등급까지만 더하므로 숨겨진 책 수가 새지 않는다.
        - 코어 권장 모양(카테고리 하나, ORDER BY created_at DESC, id DESC)으로 최근 7일만, 카테고리당 최대 COUNT_CAP행.
        - 실패하면 빈 값 (요약 바만 숨겨지고 목록은 그대로)."""
        if not _to_bool(cfg.get("SUMMARY_BAR"), True):
            return {}
        gw = self.get_db_gateway(db_type)
        c7 = self._db_cutoff(gw, 7)
        c1 = self._db_cutoff(gw, 1)
        if not c7 or not c1:
            return {}
        level_fn, kw = None, None
        if db_type in ("general", "adult"):
            table, cols = "books", "created_at, books_lv, genre, tags"
            try:
                from services.content_rating_service import ContentRatingService
                kw = ContentRatingService.get_adult_keywords()
                level_fn = ContentRatingService.compute_effective_level
            except Exception:
                level_fn = _fallback_level
        elif db_type in ("audiobook", "video"):
            table, cols = ("audiobooks" if db_type == "audiobook" else "videos"), "created_at"
        else:
            return {}
        out = {}
        for lib in lib_ids:
            try:
                rows = gw.fetch_all(
                    f"SELECT {cols} FROM {table} b WHERE b.library_id = ? AND COALESCE(b.is_deleted, 0) = 0 "
                    f"AND b.created_at >= ? ORDER BY b.created_at DESC, b.id DESC LIMIT ?",
                    (lib, c7, COUNT_CAP + 1)) or []
            except Exception as e:
                print(f"[group_new_books] count skipped ({db_type}:{lib}): {e}")
                continue
            capped = len(rows) > COUNT_CAP
            exact = None
            if capped:  # 상한을 넘은 카테고리만: 등급 상관없는 정확한 전체 수 (인덱스 범위 COUNT)
                try:
                    n7 = gw.fetch_all(f"SELECT COUNT(*) AS n FROM {table} b WHERE b.library_id = ? AND COALESCE(b.is_deleted, 0) = 0 "
                                      f"AND b.created_at >= ?", (lib, c7)) or []
                    n1 = gw.fetch_all(f"SELECT COUNT(*) AS n FROM {table} b WHERE b.library_id = ? AND COALESCE(b.is_deleted, 0) = 0 "
                                      f"AND b.created_at >= ?", (lib, c1)) or []
                    exact = [int(_row(n1[0], "n", 0) or 0), int(_row(n7[0], "n", 0) or 0)]
                except Exception as e:
                    print(f"[group_new_books] exact count skipped ({db_type}:{lib}): {e}")
            lv = {}
            for r in rows[:COUNT_CAP]:
                if level_fn is not None:
                    try:
                        key = str(int(level_fn(_row(r, "books_lv", 1), _row(r, "genre", 2), _row(r, "tags", 3), kw)))
                    except Exception:
                        key = str(_FALLBACK_LV)
                else:
                    key = "0"
                pair = lv.setdefault(key, [0, 0])
                pair[1] += 1
                if str(_row(r, "created_at", 0) or "") >= c1:
                    pair[0] += 1
            out[lib] = {"lv": lv, "cap": capped}
            if exact:
                out[lib]["all"] = exact
        return out

    def _summary_for(self, selection, libs_by_unit, counts, max_level):
        """사용자가 볼 수 있는 카테고리·등급만 더한 요약. 같은 카테고리가 여러 줄에 있어도 한 번만 센다."""
        def add(lib):
            c = counts.get(lib) or {}
            if max_level is None and isinstance(c.get("all"), list):  # 등급 제한 없음: 정확한 전체 수
                return int(c["all"][0] or 0), int(c["all"][1] or 0), False
            n24 = n7 = 0
            for key, pair in (c.get("lv") or {}).items():
                try:
                    level = int(key)
                except (TypeError, ValueError):
                    continue
                if max_level is not None and level > max_level:
                    continue
                n24 += int(pair[0] or 0)
                n7 += int(pair[1] or 0)
            return n24, n7, bool(c.get("cap"))
        seen, total24, total7, capped, units = set(), 0, 0, False, []
        for sel in selection:
            u24 = u7 = 0
            for l in libs_by_unit.get(sel["key"]) or []:
                if l["id"] not in counts:
                    continue
                n24, n7, cap = add(l["id"])
                u24 += n24
                u7 += n7
                if l["id"] not in seen:
                    seen.add(l["id"])
                    total24 += n24
                    total7 += n7
                    capped = capped or cap
            if u24 or u7:
                units.append({"key": sel["key"], "name": sel["name"], "h24": u24, "d7": u7})
        if not seen:
            return None
        return {"h24": total24, "d7": total7, "capped": capped, "units": units}

    def _recent_books(self, gw, db_type, lib_id, limit, since, fast=False):
        params = [lib_id]
        since_sql = ""
        if since:
            since_sql = " AND {a}.created_at >= ?"
            params.append(since)
        window = max(SCAN_WINDOW, limit * 10)

        if db_type in ("audiobook", "video"):
            table, alias, count_col = ("audiobooks", "a", "total_tracks") if db_type == "audiobook" else ("videos", "v", "total_episodes")
            rows = gw.fetch_all(
                f"""
                SELECT {alias}.id, {alias}.library_id, {alias}.title, {alias}.created_at,
                       {alias}.{count_col} AS total_pages
                FROM {table} {alias}
                WHERE COALESCE({alias}.is_deleted, 0) = 0
                  AND {alias}.library_id = ?{since_sql.format(a=alias)}
                ORDER BY {alias}.created_at DESC, {alias}.id DESC
                LIMIT ?
                """,
                tuple(params + [limit]),
            ) or []
            out = []
            for r in rows:
                bid = _row(r, "id")
                title = _row(r, "title") or ""
                out.append({
                    "id": bid, "library_id": _row(r, "library_id"), "title": title, "raw_title": title,
                    "series_name": title, "display": title,
                    "cover": f"/api/media/{table}/{bid}/cover", "file_format": db_type,
                    "total_pages": _row(r, "total_pages") or 0, "created_at": str(_row(r, "created_at") or ""),
                })
            return out

        if fast:
            rows = self._recent_rows_fast(gw, lib_id, limit, since, since_sql, window)
        else:
            rows = self._recent_rows_window(gw, lib_id, limit, params, since_sql, window)
        out = []
        for r in rows:
            series = _row(r, "series_name") or ""
            out.append({
                "id": _row(r, "id"),
                "library_id": _row(r, "library_id"),
                "title": _row(r, "title_alias") or _row(r, "title") or "",
                "raw_title": _row(r, "title") or "",  # 즐겨찾기 API는 원본 title로 단행본을 찾는다
                "series_name": series,
                "display": _row(r, "series_alias") or series or _row(r, "title_alias") or _row(r, "title") or "",
                "cover": self._cover_url(_row(r, "cover_image"), _row(r, "cover_updated_at")),
                "file_format": _row(r, "file_format") or "",
                "total_pages": _row(r, "total_pages") or 0,
                "created_at": str(_row(r, "created_at") or ""),
                "_books_lv": _row(r, "books_lv"), "_genre": _row(r, "genre"), "_tags": _row(r, "tags"),
            })
        return out

    _BOOK_COLS = ("b.id, b.library_id, b.title, b.title_alias, b.series_name, b.series_alias, "
                  "b.cover_image, b.cover_updated_at, b.file_format, b.total_pages, b.created_at, "
                  "b.books_lv, b.genre, b.tags")

    def _recent_rows_fast(self, gw, lib_id, limit, since, since_sql, window):
        """3.2.4+ 인덱스용: 코어 권장 모양(카테고리 하나, ORDER BY created_at DESC, id DESC, 정렬 키를 감싸지 않음)으로
        앞에서 조금만 읽고 시리즈 대표를 파이썬에서 고른다. 모자라면 창 크기만큼 한 번 더 읽는다."""
        def read(n):
            params = [lib_id] + ([since] if since else []) + [int(n)]
            return gw.fetch_all(
                f"SELECT {self._BOOK_COLS} FROM books b "
                f"WHERE b.library_id = ? AND COALESCE(b.is_deleted, 0) = 0{since_sql.format(a='b')} "
                f"ORDER BY b.created_at DESC, b.id DESC LIMIT ?",
                tuple(params)) or []

        def pick(rows):
            seen, out = set(), []
            for r in rows:
                series = _row(r, "series_name") or ""
                key = ("s", series) if series else ("b", _row(r, "id"))
                if key in seen:
                    continue
                seen.add(key)
                out.append(r)
                if len(out) >= limit:
                    break
            return out

        first = max(limit * FAST_FIRST, 30)
        rows = read(min(first, window))
        picked = pick(rows)
        if len(picked) < limit and len(rows) == min(first, window) and window > first:
            picked = pick(read(window))
        return picked

    def _recent_rows_window(self, gw, lib_id, limit, params, since_sql, window):
        """인덱스가 없을 때(3.2.3 이하): 한 번의 쿼리로 창 안에서 시리즈 대표를 고른다."""
        return gw.fetch_all(
            f"""
            SELECT x.id, x.library_id, x.title, x.title_alias, x.series_name, x.series_alias,
                   x.cover_image, x.cover_updated_at, x.file_format, x.total_pages, x.created_at,
                   x.books_lv, x.genre, x.tags
            FROM (
                SELECT r.*,
                       ROW_NUMBER() OVER (
                           PARTITION BY
                               CASE WHEN r.series_name IS NULL OR r.series_name = '' THEN r.id ELSE NULL END,
                               CASE WHEN r.series_name IS NULL OR r.series_name = '' THEN NULL ELSE r.series_name END
                           ORDER BY r.created_at DESC, r.id DESC
                       ) AS series_rank
                FROM (
                    SELECT {self._BOOK_COLS}
                    FROM books b
                    WHERE b.library_id = ? AND COALESCE(b.is_deleted, 0) = 0{since_sql.format(a='b')}
                    ORDER BY b.created_at DESC, b.id DESC
                    LIMIT {int(window)}
                ) r
            ) x
            WHERE x.series_rank = 1
            ORDER BY x.created_at DESC, x.id DESC
            LIMIT ?
            """,
            tuple(params + [limit]),
        ) or []

    # ---------------------------------------------------------------- 사용자별 거르기 (캐시 안 함)
    def _apply_user_state(self, db_type, items, user_id, role, cfg, prefs, per_group):
        """응답 직전에 사용자마다: 삭제된 책 빼기, 등급 거르기, 즐겨찾기/진행률 덧입히기, 다 읽은 책 숨기기."""
        groups = [g for g in items if g.get("type") == "group"]
        meta = next((g for g in items if g.get("type") == "meta"), {})
        ids = list({b["id"] for g in groups for b in g.get("books", []) if b.get("id") is not None})
        alive, fav, progress = set(ids), set(), {}
        if ids:
            gw = self.get_db_gateway(db_type)
            table = {"audiobook": "audiobooks", "video": "videos"}.get(db_type, "books")
            alive = set()
            for part in _chunks(ids):
                marks = ",".join("?" for _ in part)
                # 캐시 뒤에 삭제된 책은 바로 뺀다 (기본키 조회라 가볍다)
                try:
                    rows = gw.fetch_all(
                        f"SELECT id FROM {table} WHERE COALESCE(is_deleted, 0) = 0 AND id IN ({marks})", tuple(part)) or []
                    alive |= {_row(r, "id", 0) for r in rows}
                except Exception as e:
                    print(f"[group_new_books] alive check skipped: {e}")
                    alive |= set(part)
                try:
                    if db_type in ("audiobook", "video"):
                        rows = gw.fetch_all(
                            f"SELECT id FROM {table} WHERE COALESCE(is_favorite, 0) = 1 AND id IN ({marks})", tuple(part)) or []
                        fav |= {_row(r, "id", 0) for r in rows}
                    elif user_id is not None:
                        rows = gw.fetch_all(
                            f"SELECT book_id FROM user_favorites WHERE user_id = ? AND book_id IN ({marks})",
                            tuple([user_id] + part)) or []
                        fav |= {_row(r, "book_id", 0) for r in rows}
                except Exception as e:  # 부가 기능 - 실패해도 목록은 보여준다
                    print(f"[group_new_books] favorite lookup skipped: {e}")
                if db_type in ("general", "adult") and user_id is not None:
                    try:
                        rows = gw.fetch_all(
                            f"SELECT book_id, pages_read, is_completed FROM user_progress "
                            f"WHERE user_id = ? AND book_id IN ({marks})", tuple([user_id] + part)) or []
                        for r in rows:
                            progress[_row(r, "book_id", 0)] = (int(_row(r, "pages_read", 1) or 0), int(_row(r, "is_completed", 2) or 0))
                    except Exception as e:
                        print(f"[group_new_books] progress lookup skipped: {e}")

        hide_read = prefs.get("hide_read") if prefs.get("hide_read") is not None else _to_bool(cfg.get("HIDE_READ"), False)
        show_progress = _to_bool(cfg.get("SHOW_PROGRESS"), True)
        max_level = self._user_rating_max(role) if _to_bool(cfg.get("RATING_FILTER"), True) else None
        hidden_by_rating = 0
        for g in groups:
            kept = []
            for b in g.get("books", []):
                if b.get("id") not in alive:
                    continue
                lv = b.pop("lv", None)
                if max_level is not None and lv is not None and int(lv) > max_level:
                    hidden_by_rating += 1
                    continue
                b["is_favorite"] = 1 if b.get("id") in fav else 0
                pages, done = progress.get(b.get("id"), (0, 0))
                pct = None
                total = int(b.get("total_pages") or 0)
                if done:
                    pct = 100
                elif pages > 0 and str(b.get("file_format") or "").lower() == "epub":
                    pct = min(pages, 100)  # EPUB은 pages_read가 퍼센트 (코어와 같음)
                elif pages > 0 and total > 0:
                    pct = min(100, round(pages * 100 / total))
                is_read = bool(done) or (pct is not None and pct >= READ_PERCENT)
                b["is_read"] = 1 if is_read else 0
                b["progress"] = pct if (show_progress and pct is not None) else None
                if hide_read and is_read:
                    continue
                kept.append(b)
            g["books"] = kept[:per_group]
        if meta.get("hide_empty", True):
            items[:] = [g for g in items if g.get("type") != "group" or g.get("books")]
        if meta:
            meta["hide_read"] = bool(hide_read)

    def _user_rating_max(self, role):
        """코어 로그인 때 세션에 넣는 content_rating_max와 같은 기준 (관리자는 제한 없음)."""
        if role == "admin":
            return None
        try:
            val = _flask_session.get("content_rating_max", 18) if _flask_session is not None else 18
            return int(val)
        except Exception:
            return 18

    # ================================================================ 설정 / 개인 설정 / 줄 고르기
    @staticmethod
    def _limits(cfg, limit=20):
        """표시 기준 -> (그룹당 최대 권수, 기간 시작 시각 또는 None, 기준, 일수).
        - days(기본): 최근 N일 안에 추가된 책을 모두, 단 그룹당 최대 권수까지 (홈 속도 보호)
        - count: 최근 추가 순으로 N권 (기간 칸에 값이 있으면 그 기간 안에서)"""
        mode = cfg.get("LIMIT_MODE") if cfg.get("LIMIT_MODE") in ("days", "count") else "days"
        cap = _to_int(cfg.get("PER_GROUP_LIMIT"), _to_int(limit, 20, 1, MAX_CAP), 0, MAX_CAP)
        if cap == 0:
            cap = ZERO_CAP
        days = _to_int(cfg.get("RECENT_DAYS"), DEFAULT_DAYS, 0, 3650)
        if mode == "days" and days <= 0:
            days = DEFAULT_DAYS
        since = None
        if days > 0:
            since = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - days * 86400))
        return cap, since, mode, days

    def _current_user(self):
        if _flask_session is None:
            return None, None
        try:
            uid = _flask_session.get("user_id")
            role = _flask_session.get("role")
        except Exception:  # 요청 컨텍스트 밖
            return None, None
        try:
            uid = int(uid) if uid is not None else None
        except (TypeError, ValueError):
            uid = None
        return uid, role

    def _config(self, db_type):
        """코어 설정 화면은 '지금 보고 있는 세션' DB에 저장한다 - 그 세션 값이 있으면 그것을,
        없으면 일반(general) 값을 쓴다."""
        cfg = {}
        for target in ([db_type] if db_type == "general" else [db_type, "general"]):
            try:
                cfg = self.get_plugin_config(target, default={}) or {}
            except Exception:
                cfg = {}
            if cfg:
                break
        merged = {f["key"]: f.get("default") for f in self.config_schema}
        merged.update({k: v for k, v in cfg.items() if v is not None})
        return merged

    def _prefs_key(self, db_type, user_id):
        return f"PLUGIN_DATA_{PLUGIN_ID}_PREFS_{db_type}_{user_id}"

    def _load_prefs(self, db_type, user_id):
        try:
            row = self.get_db_gateway("general").get_setting(self._prefs_key(db_type, user_id), None)
            data = json.loads(row["value"]) if row and row.get("value") else {}
            return self._clean_prefs(data)
        except Exception:
            return {}

    def _save_prefs(self, db_type, user_id, prefs):
        self.get_db_gateway("general").set_setting(self._prefs_key(db_type, user_id),
                                                   json.dumps(prefs, ensure_ascii=False))

    @staticmethod
    def _clean_prefs(raw):
        raw = raw if isinstance(raw, dict) else {}
        out = {}
        hidden = [str(k) for k in (raw.get("hidden") or []) if str(k).strip()][:200]
        order = [str(k) for k in (raw.get("order") or []) if str(k).strip()][:200]
        styles = {str(k): str(v) for k, v in (raw.get("styles") or {}).items() if str(v) in STYLES}
        if hidden:
            out["hidden"] = hidden
        if order:
            out["order"] = order
        if styles:
            out["styles"] = styles
        if str(raw.get("layout") or "") in LAYOUTS:
            out["layout"] = str(raw["layout"])
        if str(raw.get("row_order") or "") in ROW_ORDERS:
            out["row_order"] = str(raw["row_order"])
        if raw.get("hide_read") is not None and raw.get("hide_read") != "":
            out["hide_read"] = _to_bool(raw.get("hide_read"))
        return out

    @staticmethod
    def _load_groups(gw):
        rows = gw.fetch_all("SELECT id, name, color FROM library_groups ORDER BY sort_order ASC, name ASC") or []
        return [{"id": _row(r, "id", 0), "name": _row(r, "name", 1) or "", "color": _row(r, "color", 2) or ""}
                for r in rows]

    @staticmethod
    def _load_libraries(gw):
        return gw.fetch_all(
            "SELECT id, group_id, name, content_kind, color, sort_order FROM libraries "
            "WHERE COALESCE(pending_delete, 0) = 0 ORDER BY sort_order ASC, name ASC"
        ) or []

    @staticmethod
    def _units(groups, libs):
        """줄로 쓸 수 있는 단위: 그룹, 그룹 없는 카테고리, 그룹 안 카테고리(parent=그룹 키, '따로 한 줄'용).
        그룹 안 카테고리는 설정에서 '따로 한 줄'을 켠 경우에만 표시된다."""
        group_ids = {g["id"] for g in groups}
        units = [{"key": str(g["id"]), "name": g["name"], "color": g["color"], "kind": "group", "parent": None}
                 for g in groups]
        for r in libs:
            gid = _row(r, "group_id", 1)
            units.append({"key": CAT_PREFIX + str(_row(r, "id", 0)), "name": _row(r, "name", 2) or "",
                          "color": _row(r, "color", 4) or "", "kind": "category",
                          "parent": str(gid) if gid in group_ids else None})
        return units

    def _admin_selection(self, units, cfg):
        """관리자 설정으로 표시할 줄 [{key, name, color, kind, style}]을 순서대로 고른다.
        units = 그룹 + 그룹에 속하지 않은 카테고리(키 'c:<id>'). '미분류'(묶음)는 설정에서 켰을 때만."""
        default_style = cfg.get("DEFAULT_STYLE") if cfg.get("DEFAULT_STYLE") in STYLES else "row"
        by_key = {u["key"]: u for u in units}
        ungrouped = {"key": UNGROUPED_KEY, "name": "미분류", "color": "", "kind": "ungrouped"}

        def entry(u, style=None):
            return {"key": u["key"], "name": u["name"], "color": u.get("color") or "", "kind": u.get("kind", "group"),
                    "style": style if style in STYLES else default_style}

        layout = _json_list(cfg.get("GROUP_LAYOUT"))
        selected = []
        if layout is not None:  # 설정 화면에서 저장한 방식
            seen = set()
            for item in layout:
                if not isinstance(item, dict):
                    continue
                key = str(item.get("key") or "")
                if not key or key in seen:
                    continue
                seen.add(key)
                if not _to_bool(item.get("show"), True):
                    continue
                if key == UNGROUPED_KEY:
                    selected.append(entry(ungrouped, item.get("style")))
                elif key in by_key:
                    selected.append(entry(by_key[key], item.get("style")))
            if _to_bool(cfg.get("NEW_GROUPS_SHOW"), True):  # 설정 뒤에 새로 만든 그룹·그룹 없는 카테고리
                for u in units:
                    if u["key"] not in seen and not u.get("parent"):
                        selected.append(entry(u))
            return selected

        # 설정 화면을 아직 저장하지 않음: 이전 방식(이름 입력) 또는 전체 자동
        wanted = _split_names(cfg.get("GROUPS"))
        excluded = {_norm(n) for n in _split_names(cfg.get("EXCLUDE_GROUPS"))}
        by_norm = {}
        for u in units:
            by_norm.setdefault(_norm(u["name"]), u)
        if wanted:
            seen = set()
            for name in wanted:
                n = _norm(name)
                if n in seen or n in excluded:
                    continue
                seen.add(n)
                if n in by_norm:
                    selected.append(entry(by_norm[n]))
                elif n in UNGROUPED_NAMES:
                    selected.append(entry(ungrouped))
            if _to_bool(cfg.get("INCLUDE_UNGROUPED"), False) and not any(x["key"] == UNGROUPED_KEY for x in selected):
                selected.append(entry(ungrouped))
            return selected
        # 전체 자동: 그룹(사이드바 순서) 다음 그룹 없는 카테고리 각각
        return [entry(u) for u in units if not u.get("parent") and _norm(u["name"]) not in excluded]

    @staticmethod
    def _apply_prefs(selection, prefs):
        hidden = set(prefs.get("hidden") or [])
        styles = prefs.get("styles") or {}
        order = prefs.get("order") or []
        rank = {k: i for i, k in enumerate(order)}
        out = []
        for i, s in enumerate(selection):
            if s["key"] in hidden:
                continue
            item = dict(s)
            if styles.get(s["key"]) in STYLES:
                item["style"] = styles[s["key"]]
            item["_rank"] = (rank.get(s["key"], len(order) + i))
            out.append(item)
        out.sort(key=lambda x: x["_rank"])
        for item in out:
            item.pop("_rank", None)
        return out

    @staticmethod
    def _db_cutoff(gw, days):
        """DB 시계 기준 'N일 전' 시각 문자열 (코어와 같은 방식: SQLite datetime('now'), MariaDB NOW()).
        created_at 기본값이 CURRENT_TIMESTAMP라 SQLite는 UTC로 저장된다 - 파이썬 시계(TZ=Asia/Seoul 등)로
        자르면 기간이 몇 시간 어긋난다. 실패하면 None (호출 쪽이 파이썬 시계로 대신한다)."""
        days = int(days)
        engine = getattr(gw, "_engine", None)
        tries = []
        if engine not in ("mariadb", "mysql"):
            tries.append(("SELECT datetime('now', ?) AS c", (f"-{days} days",)))
        if engine != "sqlite":
            tries.append(("SELECT NOW() - INTERVAL ? DAY AS c", (days,)))
        for sql, params in tries:
            try:
                rows = gw.fetch_all(sql, params)
                value = _row(rows[0], "c", 0) if rows else None
                if value:
                    return str(value)[:19]
            except Exception:
                continue
        return None

    def _annotate_badges(self, gw, db_type, books, cutoff, days):
        """코어 목록 카드와 같은 규칙의 최근 추가 배지.
        - 시리즈 전체가 기간 안에 추가됐으면 NEW, 기존 시리즈에 권이 더해졌으면 +N권.
        - 단행본/오디오북/영상은 기간 안에 추가됐으면 NEW."""
        series_books = [b for b in books if db_type in ("general", "adult") and b.get("series_name")]
        stats = {}
        if series_books:
            lib_ids = sorted({b["library_id"] for b in series_books})
            names = sorted({b["series_name"] for b in series_books})
            try:
                rows = []
                for part in _chunks(names, IN_CHUNK - len(lib_ids) - 1 if len(lib_ids) < 400 else 100):
                    rows += gw.fetch_all(
                        f"""
                        SELECT library_id, series_name, COUNT(*) AS total,
                               SUM(CASE WHEN created_at >= ? THEN 1 ELSE 0 END) AS recent
                        FROM books
                        WHERE COALESCE(is_deleted, 0) = 0
                          AND library_id IN ({",".join("?" for _ in lib_ids)})
                          AND series_name IN ({",".join("?" for _ in part)})
                        GROUP BY library_id, series_name
                        """,
                        tuple([cutoff] + lib_ids + part),
                    ) or []
                for r in rows:
                    stats[(_row(r, "library_id", 0), _row(r, "series_name", 1))] = (
                        int(_row(r, "total", 2) or 0), int(_row(r, "recent", 3) or 0))
            except Exception as e:
                print(f"[group_new_books] badge lookup skipped: {e}")
                return
        for b in books:
            if b.get("series_name") and (b.get("library_id"), b.get("series_name")) in stats:
                b["series_total"] = stats[(b.get("library_id"), b.get("series_name"))][0]
            if str(b.get("created_at") or "") < cutoff:
                continue
            total, recent = stats.get((b.get("library_id"), b.get("series_name")), (1, 1))
            recent = max(recent, 1)
            if recent >= total:
                b["badge"] = {"label": "NEW", "is_new": True, "tip": f"최근 {days}일 안에 새로 추가된 작품"}
            else:
                b["badge"] = {"label": f"+{recent}권", "is_new": False, "tip": f"최근 {days}일 안에 {recent}권 추가됨"}

    @staticmethod
    def _cover_url(cover_image, updated_at):
        """프론트 getBookCoverSrc()와 같은 규칙으로 표지 URL을 만든다. 없으면 빈 문자열(JS가 대체 표지 사용)."""
        if not cover_image:
            return ""
        try:  # 코어와 같은 캐시 갱신 타임스탬프(?t=)를 붙인다. 없으면 원본 그대로.
            from utils.cover_helper import get_cover_image_with_t
            cover_image = get_cover_image_with_t(cover_image, updated_at) or cover_image
        except Exception:
            pass
        clean = str(cover_image).strip()
        if clean.startswith(("http://", "https://", "/api/")):
            return clean
        clean = clean.lstrip("/\\")
        if clean.lower().startswith("covers/"):
            clean = clean[7:].lstrip("/\\")
        return f"/covers/{clean}" if clean and "." in clean.split("/")[-1] else ""
