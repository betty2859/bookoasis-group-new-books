# -*- coding: utf-8 -*-
"""group_new_books - 홈 화면에 "그룹별 신규 추가 도서"를 그룹마다 원하는 스타일로 보여주는 home_widget 플러그인.

- 그룹은 관리도구의 사이드바 그룹(library_groups)을 자동 인식한다.
- 관리자: 설정 화면(settings.html)에서 그룹 표시/순서/그룹별 스타일/배치(줄·탭·카드)를 정한다.
  설정은 코어 규칙대로 "지금 보고 있는 세션"의 DB에 저장되므로 세션마다 따로 정할 수 있다.
- 사용자: 위젯 아래 "내 홈 설정"에서 그룹 숨기기/순서/스타일/읽은 책 숨기기를 자기 계정에만 적용한다.
- 일반 사용자는 권한이 있는 카테고리(user_category_permissions)의 도서만 본다.
- 같은 시리즈는 가장 최근에 추가된 1권만 대표로 보여준다 (코어 "신규 추가 도서"와 같은 규칙).

계약: docs/guide_plugins.md §5-1 home_widget(+dashboard.html/css/js), §6 run_context_menu_action(위젯↔서버 RPC).
"""
import hashlib
import json
import time

from plugins.metadata.base import BaseMetadataProvider

try:  # 요청 밖(백그라운드 후크 등)에서 불려도 죽지 않게
    from flask import session as _flask_session
except Exception:  # pragma: no cover
    _flask_session = None

PLUGIN_ID = "group_new_books"
UNGROUPED_KEY = "__ungrouped__"
UNGROUPED_NAMES = {"미분류", "ungrouped", "기타"}
SCAN_WINDOW = 1000          # 그룹당 최근 N권 안에서 시리즈 대표를 고른다 (코어와 같은 기본값)
MAX_CAP = 1000              # 그룹당 최대 권수 상한 (홈 로딩 속도 보호)
ZERO_CAP = 300              # 이전 버전에서 "0 = 제한 없음"으로 저장해 둔 값은 이 상한으로 바꿔 읽는다
DEFAULT_DAYS = 7            # 기간 기준의 기본값 (코어 NEW 배지 기간과 같음)
CAT_PREFIX = "c:"           # 그룹에 속하지 않은 카테고리 하나를 한 줄로 쓰는 키
IN_CHUNK = 500              # SQLite 변수 개수 제한(오래된 버전 999개)을 피하려고 IN 목록을 나눈다


def _chunks(seq, n=IN_CHUNK):
    seq = list(seq)
    for i in range(0, len(seq), n):
        yield seq[i:i + n]
READ_PERCENT = 95           # 코어 BOOK_COMPLETE_PERCENT 기본값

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
        {"key": "CACHE_TTL", "label": "캐시 시간(초)", "type": "number", "default": 300},
    ]

    home_widget = {
        "title": "그룹별 신규 추가 도서",
        "subtitle": "사이드바 그룹마다 최근 추가된 도서",
        "provider": "group_new_books",
        "icon": "fa-solid fa-layer-group",
        "order": 35,          # 코어 '신규 추가 도서'(30) 바로 뒤
        "limit": 20,
        "sessions": "all",
        "layout": "full",
        "frame": "none",      # BookOasis 2.9.4+
    }

    # 환경설정 → 플러그인 설정의 "업데이트" 버튼: GitHub의 VERSION이 더 높을 때만 아래 파일들을 받아 교체한다
    update_manifest = {
        "enabled": True,
        "provider": "github-raw",
        "raw_base_url": "https://raw.githubusercontent.com/betty2859/bookoasis-group-new-books/main/group_new_books",
        "files": [
            "group_new_books.py", "__init__.py", "VERSION", "README.md",
            "dashboard.html", "dashboard.css", "dashboard.js",
            "settings.html", "settings.css", "settings.js",
        ],
        "version_file": "VERSION",
        "version_key": "plugin version",
        "show_sample_update_button": True,
    }

    # ---------------------------------------------------------------- 필수 계약
    def search(self, db_type, query):
        return []

    def apply(self, db_type, book_id, item_data):
        return False, "그룹별 신규 추가 도서 플러그인은 메타데이터 적용을 지원하지 않습니다."

    def get_context_menu_items(self, db_type, context):
        return []  # 코어 도서 메뉴에는 아무것도 추가하지 않는다 (액션 API만 위젯 RPC로 사용)

    # ---------------------------------------------------------------- 스캔 후크: 캐시 즉시 무효화
    def on_scan_new_books_detected(self, db_type, payload):
        self._bump_generation(db_type)
        return {"success": True, "message": "group_new_books cache invalidated"}

    def _bump_generation(self, db_type):
        self.cache_set(f"gen:{db_type or 'general'}", str(time.time()))

    # ---------------------------------------------------------------- 위젯 ↔ 서버 RPC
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

        if action_id == "gnb.admin.load":
            if role != "admin":
                return {"success": False, "error": "관리자만 사용할 수 있습니다."}
            gw = self.get_db_gateway(db_type)
            groups = self._load_groups(gw)
            libs = self._load_libraries(gw)
            group_ids = {g["id"] for g in groups}
            counts = {}
            for r in libs:
                gid = _row(r, "group_id", 1)
                key = str(gid) if gid in group_ids else UNGROUPED_KEY
                counts[key] = counts.get(key, 0) + 1
            available = []
            for u in self._units(groups, libs):
                available.append(dict(u, categories=counts.get(u["key"], 0) if u["kind"] == "group" else 1))
            # 미분류(묶음)의 카테고리 = 그룹 없는 카테고리 (설정 화면에서 펼쳐 보기용)
            available.append({"key": UNGROUPED_KEY, "name": "미분류 (그룹 없는 카테고리 묶음)", "color": "",
                              "kind": "ungrouped", "categories": counts.get(UNGROUPED_KEY, 0)})
            return {"success": True, "db_type": db_type, "groups": available,
                    "config": self._config(db_type), "styles": STYLES, "layouts": LAYOUTS}

        return {"success": False, "error": f"알 수 없는 동작입니다: {action_id}"}

    # ---------------------------------------------------------------- 홈 위젯 데이터
    def get_dashboard_data(self, db_type, limit=20):
        db_type = db_type or "general"
        user_id, role = self._current_user()
        if user_id is None and role != "admin":
            return {"success": True, "items": []}

        cfg = self._config(db_type)
        allow_prefs = _to_bool(cfg.get("ALLOW_USER_PREFS"), True)
        prefs = self._load_prefs(db_type, user_id) if (allow_prefs and user_id is not None) else {}
        per_group, _since, _mode, _days = self._limits(cfg, limit)
        ttl = _to_int(cfg.get("CACHE_TTL"), 300, 0, 86400)

        cache_key = None
        items = None
        if ttl > 0:
            gen = self.cache_get(f"gen:{db_type}") or "0"
            cache_key = f"v3:{db_type}:{user_id}:{role}:{per_group}:{gen}:{_hash(cfg)}:{_hash(prefs)}"
            cached = self.cache_get(cache_key)
            if cached:
                try:
                    items = json.loads(cached)
                except ValueError:
                    items = None
        if items is None:
            items = self._build(db_type, user_id, role, cfg, prefs, per_group)
            if cache_key:
                self.cache_set(cache_key, json.dumps(items, ensure_ascii=False, default=str), ttl=ttl)

        # 사용자가 바로 바꾸는 값(즐겨찾기/진행률)은 캐시하지 않고 매번 덧입힌다
        self._apply_user_state(db_type, items, user_id, cfg, prefs, per_group)
        return {"success": True, "items": items}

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

    # ---------------------------------------------------------------- 설정/개인 설정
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
        if raw.get("hide_read") is not None and raw.get("hide_read") != "":
            out["hide_read"] = _to_bool(raw.get("hide_read"))
        return out

    # ---------------------------------------------------------------- 그룹 선택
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

    # ---------------------------------------------------------------- 데이터 만들기 (캐시 대상)
    def _build(self, db_type, user_id, role, cfg, prefs, per_group):
        gw = self.get_db_gateway(db_type)
        groups = self._load_groups(gw)
        group_ids = {g["id"] for g in groups}

        libs = self._load_libraries(gw)
        try:
            kinds = {_row(r, "code", 0): _row(r, "name", 1) for r in (gw.fetch_all("SELECT code, name FROM library_kinds") or [])}
        except Exception:
            kinds = {}

        allowed = None
        if role != "admin":
            rows = gw.fetch_all(
                "SELECT library_id FROM user_category_permissions WHERE user_id = ? AND has_access = 1",
                (user_id,),
            ) or []
            allowed = {_row(r, "library_id", 0) for r in rows}

        lib_labels, libs_by_group = {}, {}
        cat_excluded = {str(x) for x in (_json_list(cfg.get("CATEGORY_EXCLUDE")) or [])}
        for r in libs:
            lib_id, gid, name = _row(r, "id", 0), _row(r, "group_id", 1), _row(r, "name", 2) or ""
            code = _row(r, "content_kind", 3) or ""
            kind = kinds.get(code) or (code if code and code != "unspecified" else "미지정")
            lib_labels[lib_id] = f"{name} · {kind}"
            if allowed is not None and lib_id not in allowed:
                continue
            info = {"id": lib_id, "name": name}
            # 자기 줄('따로 한 줄' 또는 그룹 없는 카테고리)에는 항상 들어간다
            libs_by_group.setdefault(CAT_PREFIX + str(lib_id), []).append(info)
            if str(lib_id) in cat_excluded:  # 그룹 줄 / 미분류(묶음) 줄에서는 뺀다
                continue
            libs_by_group.setdefault(str(gid) if gid in group_ids else UNGROUPED_KEY, []).append(info)

        admin_sel = self._admin_selection(self._units(groups, libs), cfg)
        selection = self._apply_prefs(admin_sel, prefs)

        title_fmt = str(cfg.get("TITLE_FORMAT") or "{group} 신규 추가 도서")
        _cap, since, limit_mode, recent_days = self._limits(cfg)
        badge_days = _to_int(cfg.get("BADGE_DAYS"), 7, 1, 365)
        badge_cutoff = None
        if _to_bool(cfg.get("SHOW_RECENT_BADGE"), True):
            badge_cutoff = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - badge_days * 86400))
        # 다 읽은 책을 숨기면 줄이 비지 않게 넉넉히 가져온 뒤 _apply_user_state에서 자른다
        fetch_n = min(per_group * 2, MAX_CAP * 2)

        group_items = []
        for sel in selection:
            libs_in = libs_by_group.get(sel["key"]) or []
            lib_ids = [l["id"] for l in libs_in]
            books = self._recent_books(gw, db_type, lib_ids, fetch_n, since) if lib_ids else []
            for b in books:
                b["category"] = lib_labels.get(b.get("library_id"), "")
            if books and badge_cutoff:
                self._annotate_badges(gw, db_type, books, badge_cutoff, badge_days)
            try:
                title = title_fmt.format(group=sel["name"])
            except (KeyError, IndexError, ValueError):
                title = f"{sel['name']} 신규 추가 도서"
            group_items.append({
                "type": "group",
                "kind": sel.get("kind", "group"),
                "key": sel["key"],
                "group_name": sel["name"],
                "title": title,
                "color": sel["color"],
                "style": sel["style"],
                "libraries": libs_in,   # 제목 클릭 → 카테고리 목록
                "books": books,
            })

        layout = prefs.get("layout") if prefs.get("layout") in LAYOUTS else (
            cfg.get("LAYOUT") if cfg.get("LAYOUT") in LAYOUTS else "rows")
        meta = {
            "type": "meta",
            "db_type": db_type,
            "is_admin": role == "admin",
            "layout": layout,
            "allow_prefs": _to_bool(cfg.get("ALLOW_USER_PREFS"), True) and user_id is not None,
            "show_progress": _to_bool(cfg.get("SHOW_PROGRESS"), True),
            "per_group": per_group,
            "limit_mode": limit_mode,
            "recent_days": recent_days,
            # 사용자 "내 홈 설정" 패널용: 관리자가 켠 그룹 전체(사용자가 숨긴 것 포함)
            "available": [{"key": s["key"], "name": s["name"], "style": s["style"]} for s in admin_sel],
            "prefs": prefs,
            "styles": STYLES,
            "layouts": LAYOUTS,
            "hide_empty": _to_bool(cfg.get("HIDE_EMPTY"), True),
        }
        return [meta] + group_items

    # ---------------------------------------------------------------- 사용자 상태 덧입히기 (캐시 안 함)
    def _apply_user_state(self, db_type, items, user_id, cfg, prefs, per_group):
        groups = [g for g in items if g.get("type") == "group"]
        meta = next((g for g in items if g.get("type") == "meta"), {})
        ids = [b["id"] for g in groups for b in g.get("books", []) if b.get("id") is not None]
        fav, progress = set(), {}
        if ids:
            gw = self.get_db_gateway(db_type)
            for part in _chunks(ids):
                marks = ",".join("?" for _ in part)
                try:
                    if db_type in ("audiobook", "video"):
                        table = "audiobooks" if db_type == "audiobook" else "videos"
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
        for g in groups:
            kept = []
            for b in g.get("books", []):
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

    # ---------------------------------------------------------------- 조회
    def _recent_books(self, gw, db_type, lib_ids, limit, since):
        # 시리즈 대표를 고를 최근 범위: 기본 1000권, 많이 보여줄수록 넓히고 제한 없음이면 그룹 전체
        window_sql = f"LIMIT {max(SCAN_WINDOW, limit * 10)}"
        marks = ",".join("?" for _ in lib_ids)
        params = list(lib_ids)
        since_sql = ""
        if since:
            since_sql = " AND {a}.created_at >= ?"
            params.append(since)

        if db_type in ("audiobook", "video"):
            table, alias, count_col = ("audiobooks", "a", "total_tracks") if db_type == "audiobook" else ("videos", "v", "total_episodes")
            rows = gw.fetch_all(
                f"""
                SELECT {alias}.id, {alias}.library_id, {alias}.title, {alias}.created_at,
                       {alias}.{count_col} AS total_pages
                FROM {table} {alias}
                WHERE COALESCE({alias}.is_deleted, 0) = 0
                  AND {alias}.library_id IN ({marks}){since_sql.format(a=alias)}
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

        rows = gw.fetch_all(
            f"""
            SELECT x.id, x.library_id, x.title, x.title_alias, x.series_name, x.series_alias,
                   x.cover_image, x.cover_updated_at, x.file_format, x.total_pages, x.created_at
            FROM (
                SELECT r.*,
                       ROW_NUMBER() OVER (
                           PARTITION BY r.library_id,
                               CASE WHEN r.series_name IS NULL OR r.series_name = '' THEN r.id ELSE NULL END,
                               CASE WHEN r.series_name IS NULL OR r.series_name = '' THEN NULL ELSE r.series_name END
                           ORDER BY r.created_at DESC, r.id DESC
                       ) AS series_rank
                FROM (
                    SELECT b.id, b.library_id, b.title, b.title_alias, b.series_name, b.series_alias,
                           b.cover_image, b.cover_updated_at, b.file_format, b.total_pages, b.created_at
                    FROM books b
                    WHERE COALESCE(b.is_deleted, 0) = 0
                      AND b.library_id IN ({marks}){since_sql.format(a='b')}
                    ORDER BY b.created_at DESC, b.id DESC
                    {window_sql}
                ) r
            ) x
            WHERE x.series_rank = 1
            ORDER BY x.created_at DESC, x.id DESC
            LIMIT ?
            """,
            tuple(params + [limit]),
        ) or []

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
            })
        return out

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
