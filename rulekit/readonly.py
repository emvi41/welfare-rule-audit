"""Read-only guards for the company MCP servers (user, 12-11).

Why: the user said the Oracle MCP (oracle19c-mcp) *can* run INSERT/UPDATE/DELETE and must never be made to, and
that the GitLab MCP (gitlab, about 120 tools) can do anything in GitLab and must only read. The skill says so;
this module is the second lock in the tool layer:

- check_sql(sql): a statement is accepted only when it is one SELECT (or WITH ... SELECT) with no data-changing,
  definition, transaction or PL/SQL keyword outside comments and string literals, no FOR UPDATE, no SELECT INTO.
  Every DB value or PL/SQL text the kit stores must carry the query that produced it, and that query must pass.
  Limit, said plainly: a function called inside a SELECT can still write through an autonomous transaction. The
  real block is the database account's privileges; this check refuses the obvious cases and keeps evidence.
- classify_tool(name): a GitLab tool name is 'read' only when its words are read verbs and no write verb;
  'write' when any write verb appears; otherwise 'unknown' (a person decides). Tool names are not hard-coded:
  Qwen lists the server's tools at run time and records the choice with mcp_tools_put (api).
"""
import re

SERVERS = {
    "oracle19c-mcp": "오라클 19c: 기준 테이블 조회, 테이블 명세, PL/SQL·FUNCTION 스크립트 확인(SELECT만)",
    "ssis-api": "와이즈메타: 표준용어·표준단어·공통코드 뜻",
    "gitlab": "GitLab: 2단계 소스 읽기(읽기 도구만)",
}
# roles a chosen tool may serve, per server
ROLES = {
    "oracle19c-mcp": ("query", "table_spec", "source_text"),
    "ssis-api": ("term_search", "word_search", "code_search"),
    "gitlab": ("file_read", "tree_list", "search", "commit_read", "branch_list"),
}

_WRITE_SQL = ("INSERT", "UPDATE", "DELETE", "MERGE", "UPSERT", "DROP", "CREATE", "ALTER", "TRUNCATE", "RENAME",
              "GRANT", "REVOKE", "COMMENT", "PURGE", "FLASHBACK", "LOCK", "COMMIT", "ROLLBACK", "SAVEPOINT",
              "BEGIN", "DECLARE", "CALL", "EXEC", "EXECUTE", "ANALYZE", "AUDIT", "NOAUDIT", "ASSOCIATE",
              "DISASSOCIATE", "SET", "SHUTDOWN", "STARTUP")


def _strip(sql: str) -> str:
    """The statement with comments removed and string literals / quoted identifiers blanked, so a keyword inside
    'text' or "NAME" or -- a comment is not read as a command."""
    out, i, n = [], 0, len(sql)
    while i < n:
        c = sql[i]
        if sql.startswith("--", i):
            j = sql.find("\n", i)
            i = n if j < 0 else j
            continue
        if sql.startswith("/*", i):
            j = sql.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
            continue
        if c in ("'", '"'):
            j = i + 1
            while j < n:
                if sql[j] == c:
                    if j + 1 < n and sql[j + 1] == c:  # '' or "" inside the literal
                        j += 2
                        continue
                    break
                j += 1
            out.append(" " + "x" + " ")
            i = j + 1
            continue
        if (c in "qQ" and i + 2 < n and sql[i + 1] == "'"):  # Oracle q'[ ... ]'
            close = {"[": "]", "(": ")", "{": "}", "<": ">"}.get(sql[i + 2], sql[i + 2])
            j = sql.find(close + "'", i + 3)
            i = n if j < 0 else j + 2
            out.append(" x ")
            continue
        out.append(c)
        i += 1
    return "".join(out)


def check_sql(sql) -> dict:
    """{'ok': True} for one read-only SELECT / WITH ... SELECT; else {'ok': False, 'why': [...]}"""
    if not isinstance(sql, str) or not sql.strip():
        return {"ok": False, "why": ["조회문이 없습니다: 값을 낸 SELECT 문을 함께 남깁니다"]}
    body = _strip(sql).strip()
    why = []
    stmts = [s for s in body.split(";") if s.strip()]
    if len(stmts) != 1:
        why.append(f"문장이 {len(stmts)}개입니다: SELECT 한 문장만 됩니다")
    words = re.findall(r"[A-Za-z_][A-Za-z0-9_$#]*", body.upper())
    if not words or words[0] not in ("SELECT", "WITH"):
        why.append(f"SELECT나 WITH로 시작해야 합니다(시작: {words[0] if words else '없음'})")
    if words and words[0] == "WITH" and "SELECT" not in words:
        why.append("WITH 뒤에 SELECT가 없습니다")
    bad = sorted({w for w in words if w in _WRITE_SQL})
    # 'SET' only appears in UPDATE ... SET or SET TRANSACTION; never in a plain SELECT. COMMENT may be a column
    # name: refuse only as a command (start of a statement), which the first-word check already covers.
    bad = [w for w in bad if w != "COMMENT"]
    if bad:
        why.append("쓰기·정의·트랜잭션·PL/SQL 낱말이 있습니다: " + ", ".join(bad))
    if re.search(r"\bFOR\s+UPDATE\b", body, re.I):
        why.append("FOR UPDATE는 행을 잠급니다")
    if re.search(r"\bINTO\b", body, re.I):
        why.append("SELECT INTO는 PL/SQL 문입니다")
    if re.search(r"\bDBMS_(SQL|JOB|SCHEDULER|LOCK|PIPE|AQ|ALERT|UTILITY|STATS|REDEFINITION|LOB\.WRITE)", body, re.I):
        why.append("부작용이 있을 수 있는 DBMS_ 패키지 호출입니다")
    return {"ok": not why, "why": why} if why else {"ok": True}


_READ_VERBS = ("get", "list", "search", "read", "show", "view", "fetch", "find", "describe", "download",
               "blob", "tree", "raw", "diff", "compare", "browse", "query", "lookup", "status", "info", "count")
_WRITE_VERBS = ("create", "update", "delete", "remove", "merge", "push", "commit", "approve", "unapprove", "close",
                "reopen", "edit", "set", "add", "cancel", "retry", "run", "trigger", "play", "post", "put", "patch",
                "upload", "fork", "move", "transfer", "archive", "unarchive", "protect", "unprotect", "revert",
                "cherry", "rebase", "accept", "publish", "import", "export", "execute", "write", "assign",
                "unassign", "subscribe", "unsubscribe", "star", "unstar", "lock", "unlock", "erase", "restore",
                "rename", "share", "invite", "block", "unblock", "resolve", "mark", "toggle", "enable", "disable",
                "start", "stop", "promote", "rotate", "revoke", "change", "save", "submit", "send", "new")


def _words(name: str) -> list:
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(name or ""))
    return [w for w in re.split(r"[^A-Za-z0-9]+", s.lower()) if w]


# verbs that are never nouns in a tool name: their presence anywhere makes the tool a writer
_STRICT_WRITE = ("create", "update", "delete", "remove", "set", "add", "edit", "approve", "unapprove", "accept",
                 "revert", "cancel", "retry", "run", "trigger", "play", "publish", "upload", "write", "erase",
                 "transfer", "protect", "unprotect", "archive", "unarchive", "lock", "unlock", "rename", "share",
                 "invite", "resolve", "subscribe", "unsubscribe", "patch", "put", "execute", "rebase", "cherry",
                 "fork", "move", "import", "restore", "rotate", "revoke", "enable", "disable", "toggle", "save",
                 "submit", "send", "assign", "unassign", "star", "unstar", "block", "unblock", "promote", "mark")


def classify_tool(name: str) -> str:
    """'read' | 'write' | 'unknown' from the words of a tool name (verb_object, any naming style).
    The first word is the verb: get_merge_request reads, merge_merge_request writes. A strict write verb
    anywhere (get_or_create_label) makes it a writer. Neither: 'unknown', a person decides."""
    ws = _words(name)
    if not ws:
        return "unknown"
    if any(w in _STRICT_WRITE for w in ws) or ws[0] in _WRITE_VERBS:
        return "write"
    if ws[0] in _READ_VERBS:
        return "read"
    return "unknown"
