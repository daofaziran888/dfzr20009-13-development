"""Durable module records; a write transaction holds its snapshot through validation."""

from contextlib import closing, contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import sqlite3

from app.seed import LOGISTICS_SEED, SEED_ROWS


class Store:
    def __init__(self):
        self.path = Path(os.environ.get("WORKBENCH_DB", "runtime/workbench.sqlite3"))
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.active = ContextVar("workbench_transaction", default=None)
        self.logistics_active = ContextVar("workbench_logistics_transaction", default=None)
        with closing(self.connect()) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS modules (name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO modules VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in SEED_ROWS.items()
                ],
            )
            # 巡展物流（车次、封箱清单/批次出库）独立于 18 个业务模块存放。
            db.execute(
                "CREATE TABLE IF NOT EXISTS logistics_records "
                "(name TEXT PRIMARY KEY, records TEXT NOT NULL)"
            )
            db.executemany(
                "INSERT OR IGNORE INTO logistics_records VALUES (?,?)",
                [
                    (name, json.dumps(rows, ensure_ascii=False))
                    for name, rows in LOGISTICS_SEED.items()
                ],
            )

    def connect(self):
        return sqlite3.connect(self.path, timeout=10)

    def reset_runtime_state(self) -> None:
        """测试支持：切换数据库文件后清掉事务上下文，强制后续调用重新读盘。"""
        self.active.set(None)
        self.logistics_active.set(None)

    @contextmanager
    def edit(self, module):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self.read(db, module)
            token = self.active.set((db, module, records))
            try:
                yield
                db.execute(
                    "UPDATE modules SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), module),
                )
            finally:
                self.active.reset(token)

    @staticmethod
    def _read_table(db, table: str, name: str):
        row = db.execute(
            f"SELECT records FROM {table} WHERE name=?", (name,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    @contextmanager
    def edit_logistics(self, name: str):
        """编辑巡展物流记录（logistics_records 表），与业务模块事务互不嵌套。"""
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            records = self._read_table(db, "logistics_records", name)
            token = self.logistics_active.set((db, name, records))
            try:
                yield records
                db.execute(
                    "UPDATE logistics_records SET records=? WHERE name=?",
                    (json.dumps(records, ensure_ascii=False), name),
                )
            finally:
                self.logistics_active.reset(token)

    def logistics_rows(self, name: str):
        active = self.logistics_active.get()
        if active:
            db, current, records = active
            return records if name == current else self._read_table(
                db, "logistics_records", name)
        with closing(self.connect()) as db:
            return self._read_table(db, "logistics_records", name)

    @staticmethod
    def read(db, module):
        row = db.execute(
            "SELECT records FROM modules WHERE name=?", (module,)
        ).fetchone()
        return json.loads(row[0]) if row else []

    def module_names(self):
        return sorted(SEED_ROWS)

    def rows(self, module):
        active = self.active.get()
        if active:
            db, current, records = active
            return records if module == current else self.read(db, module)
        with closing(self.connect()) as db:
            return self.read(db, module)

    def find(self, module, entry_id):
        return next((row for row in self.rows(module) if row["id"] == entry_id), None)

    def cross_ref(self, module, field: str, value):
        """跨模块查询：在指定模块中按字段值查找记录。"""
        rows = self.rows(module)
        return [row for row in rows if row.get(field) == value]

    def cross_ref_one(self, module, field: str, value):
        """跨模块查询单条记录。"""
        results = self.cross_ref(module, field, value)
        return results[0] if results else None

    def cross_exists(self, module, field: str, value) -> bool:
        """检查跨模块记录是否存在。"""
        return any(row.get(field) == value for row in self.rows(module))

    def overview(self):
        with closing(self.connect()) as db:
            modules = []
            for key, encoded in db.execute(
                "SELECT name, records FROM modules ORDER BY name"
            ):
                rows = json.loads(encoded)
                modules.append(
                    dict(
                        name=key,
                        created=len(rows),
                        pending=sum(bool(r.get("pending")) for r in rows),
                        abnormal=sum(bool(r.get("abnormal")) for r in rows),
                    )
                )
        cards = [{"label": "业务模块", "value": len(modules)}]
        for field, label in [
            ("created", "记录总数"),
            ("pending", "待处理"),
            ("abnormal", "异常量"),
        ]:
            cards.append({"label": label, "value": sum(row[field] for row in modules)})
        return {"cards": cards, "modules": modules}


store = Store()
