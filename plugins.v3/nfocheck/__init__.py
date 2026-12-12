"""MoviePilot V3 元数据巡检 plugin."""
import copy
import threading
from pathlib import Path
import xml.etree.ElementTree as ET
from functools import wraps
from typing import Literal
from fastapi import Depends, HTTPException
from pydantic import BaseModel, Field
from app.api.deps import get_current_active_manage_user
from app.sdk.plugin import _PluginBase
from app.sdk.logging import logger
from .api_models import (BackupDetailData, DeletePendingData, DeleteRunsData, LiveData, OkData, PendingData, ReportData,
                         SettingsData, StatusData, StopData)
from .config import ASSETS, Config, defaults
from .fields import NFO_FIELDS
from .adapters import MoviePilotSource
from .emby import EmbyGateway
from .engine import Engine
from .errors import safe_message
from .translation import TranslationBridge
from .core import parse_nfo
from .manual_api import ManualAPI


def lifecycle(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        with self._lifecycle_lock:
            return method(self, *args, **kwargs)
    return wrapped


class Operation(BaseModel):
    operation: Literal["inspect", "run", "repair", "resume", "refresh", "refresh_pending", "restore", "ignore"] = "inspect"
    run_id: str | None = None
    set_ids: list[str] | None = None
    ids: list[str] | None = None
    dry_run: bool = True
    retry: bool = False
    undo: bool = False
    backup_id: str | None = None
    sync: bool = False
    translation_overwrite: bool = False
    translation_force: bool = False


class DeleteRuns(BaseModel):
    ids: list[str] = Field(min_length=1, max_length=1000)


class DeletePending(BaseModel):
    keys: list[str] = Field(min_length=1, max_length=1000)


class NfoCheck(_PluginBase, ManualAPI):
    plugin_name = "元数据巡检"
    plugin_desc = "按多套规则巡检 NFO 与图片，选择性补刮并通知 Emby 刷新。"
    plugin_icon = "https://raw.githubusercontent.com/JKRaks/mpp-nfochecker/main/plugins.v3/nfocheck/icon.png"
    plugin_version = "1.4.0"
    _lifecycle_lock = threading.RLock()
    plugin_author = "NfoCheck Contributors"
    author_url = ""
    plugin_config_prefix = "nfocheck_"
    plugin_order = 50
    auth_level = 1

    @lifecycle
    def init_plugin(self, config=None):
        self.stop_service()
        self._raw_config = copy.deepcopy(config or defaults())
        parsed = Config.model_validate(self._raw_config)
        self.engine = Engine(parsed.model_dump(), self.get_data_path(), MoviePilotSource(), EmbyGateway, self._notify)

    @lifecycle
    def stop_service(self):
        engine = getattr(self, "engine", None)
        if not engine:
            return
        engine.stop.set()
        if engine.thread and engine.thread.is_alive():
            engine.thread.join(timeout=35)
        if engine.lock.locked():
            raise RuntimeError("巡检任务仍在退出，请稍后重载，避免同时写入")

    def get_state(self):
        return bool(getattr(self, "engine", None) and self.engine.config.enabled)

    @staticmethod
    def get_render_mode():
        return "vue", "dist/assets"

    def get_form(self):
        return [], defaults()

    def get_page(self):
        return []

    @staticmethod
    def get_command():
        return []

    def get_service(self):
        return []

    def _notify(self, text, report):
        config = self.engine.config
        if config.notify == "off":
            return
        issues = report["errors"] or any(i["hits"] or i["conflicts"] or any(s["status"] not in {"complete", "verified"} for s in i["sync"]) for i in report["items"])
        if config.notify == "issues" and not issues:
            return
        from app.schemas.types import NotificationChannel, MessageType
        candidates = [i for i in report["items"] if i.get("attempted") or i.get("results") or i.get("sync")]
        def priority(item):
            failed = any(r.get("status") in {"failed", "unimproved", "manual"} for r in item.get("results", {}).values())
            pending = any(r.get("status") not in {"complete", "verified"} for r in item.get("sync", []))
            return (not failed, not pending)
        candidates.sort(key=priority)
        prefix = "处理记录示例（失败及待确认优先）"
        if report["dry_run"]:
            candidates = [i for i in report["items"] if i["hits"] or i["conflicts"]]
            prefix = "试运行命中示例（未执行修补）"
        examples = [prefix] + [i["target"]["path"] for i in candidates[:5]] if candidates else []
        for channel in config.notify_channels or [None]:
            try:
                self.post_message(channel=NotificationChannel(channel) if channel else None, mtype=MessageType.Plugin,
                                  title="元数据巡检" + ("（试运行）" if report["dry_run"] else ""),
                                  text=text + ("\n" + "\n".join(examples) if examples else ""))
            except Exception as exc:
                logger.warning(f"元数据巡检通知失败：{type(exc).__name__}")

    def api_settings(self, user=Depends(get_current_active_manage_user)):
        from app.sdk.services import MediaServerHelper
        from app.schemas.types import NotificationChannel
        return {"config": self.engine.config.model_dump(), "assets": ASSETS, "nfo_fields": NFO_FIELDS, "translation": TranslationBridge.describe(),
                "servers": list(MediaServerHelper().get_services(type_filter="emby")),
                "channels": [{"title": c.value, "value": c.value} for c in NotificationChannel]}

    @lifecycle
    def api_save(self, payload: Config, user=Depends(get_current_active_manage_user)):
        if self.engine.lock.locked():
            raise HTTPException(409, "任务运行中，请停止后保存设置")
        if self._raw_config.get("version", 1) < 2:
            store = self.engine.store
            (store.directory / "migration-1.1.0").mkdir(exist_ok=True)
            if not (store.directory / "migration-1.1.0/config.json").exists():
                store.write("migration-1.1.0/config", self._raw_config)
        if self._raw_config.get("version", 1) < 3:
            directory = self.engine.store.directory / "migration-1.2.0"
            directory.mkdir(exist_ok=True)
            if not (directory / "config.json").exists():
                self.engine.store.write("migration-1.2.0/config", self._raw_config)
        payload.version = 3
        self.update_config(payload.model_dump())
        self.init_plugin(payload.model_dump())
        return {"ok": True}

    def api_status(self, include_backups: bool = False, user=Depends(get_current_active_manage_user)):
        result = {"live": dict(self.engine.live), "runs": self.engine.store.reports(),
                  "pending_count": len(self.engine.store.read_state("pending_sync"))}
        if include_backups:
            result["backups"] = self.engine.store.read("backups", [])
        return result

    def api_report(self, run_id: str, page: int = 1, page_size: int = 100, query: str = "", status: str = "",
                   kind: str = "", rule_set: str = "", ids_only: bool = False, user=Depends(get_current_active_manage_user)):
        try:
            return self.engine.store.report_page(run_id, page, page_size, query, status, kind, rule_set, ids_only,
                                                 config=self.engine.config)
        except ValueError as exc:
            raise HTTPException(404, str(exc)) from exc

    @lifecycle
    def api_delete_runs(self, payload: DeleteRuns, user=Depends(get_current_active_manage_user)):
        if not self.engine.lock.acquire(False):
            raise HTTPException(409, "任务运行中，请结束后删除运行记录")
        try:
            deleted = self.engine.store.delete_reports(payload.ids)
            if self.engine.live.get("run_id") in payload.ids:
                self.engine.live["run_id"] = None
            return {"deleted": deleted}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        finally:
            self.engine.lock.release()

    @lifecycle
    def api_start(self, payload: Operation, user=Depends(get_current_active_manage_user)):
        params = payload.model_dump(exclude={"operation"})
        if (payload.translation_overwrite or payload.translation_force) and (payload.operation != "repair" or not payload.ids):
            raise HTTPException(422, "覆盖本地字段或强制重译只允许用于明确选中的修复任务")
        if payload.operation in {"repair", "resume", "refresh", "ignore"} and not payload.run_id:
            raise HTTPException(422, "缺少运行编号")
        if payload.operation == "restore" and not payload.backup_id:
            raise HTTPException(422, "缺少备份编号")
        if payload.operation in {"repair", "resume", "refresh", "refresh_pending", "restore"} or payload.operation == "run" and not payload.dry_run:
            if not self.get_state():
                raise HTTPException(409, "请先启用插件")
        if payload.operation == "resume":
            try:
                if self.engine.store.report(payload.run_id)["dry_run"]:
                    raise HTTPException(422, "试运行记录不能继续执行")
            except ValueError as exc:
                raise HTTPException(404, str(exc)) from exc
        try:
            return self.engine.start(payload.operation, **params, notify=payload.operation != "ignore")
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from exc

    def api_pending(self, page: int = 1, page_size: int = 100, user=Depends(get_current_active_manage_user)):
        return self.engine.store.pending_page(page, page_size)

    @lifecycle
    def api_delete_pending(self, payload: DeletePending, user=Depends(get_current_active_manage_user)):
        if not self.engine.lock.acquire(False):
            raise HTTPException(409, "任务运行中，请结束后移出待同步任务")
        try:
            return self.engine.store.delete_pending(payload.keys)
        finally:
            self.engine.lock.release()

    def api_backup_detail(self, id: str, user=Depends(get_current_active_manage_user)):
        entry = next((b for b in self.engine.store.read("backups", []) if b.get("id") == id), None)
        if not entry:
            raise HTTPException(404, "备份记录不存在或已清理")
        if entry.get("asset") != "nfo":
            raise HTTPException(422, "此入口仅查看 NFO 备份")
        path = Path(entry["backup"])
        try:
            if path.is_symlink() or not path.is_file():
                raise HTTPException(404, "备份文件不存在或不可读取")
            with path.open("rb") as stream:
                raw = stream.read(2 * 1024 * 1024 + 1)
            if len(raw) > 2 * 1024 * 1024:
                raise HTTPException(413, "备份超过 2 MiB 预览上限，请在备份目录查看")
            try:
                nfo = raw.decode("utf-8-sig")
            except UnicodeDecodeError:
                nfo = ET.tostring(parse_nfo(raw), encoding="unicode")
        except FileNotFoundError:
            raise HTTPException(404, "备份文件已被清理") from None
        except (ValueError, ET.ParseError):
            raise HTTPException(422, "备份编码或 XML 无法解析") from None
        except OSError:
            raise HTTPException(503, "暂时无法读取备份文件") from None
        return {"backup": {k: entry.get(k) for k in ("id", "path", "created", "committed", "asset")}, "nfo": nfo}

    def api_stop(self, user=Depends(get_current_active_manage_user)):
        self.engine.stop.set()
        return {"ok": True, "message": "将在当前文件操作结束后停止"}

    def get_api(self):
        # 每个普通 JSON 路由声明与实际输出一致的响应模型，直接返回业务对象（不使用 schemas.Response 外层包装）。
        routes = [
            ("settings", self.api_settings, "GET", SettingsData),
            ("settings", self.api_save, "POST", OkData),
            ("status", self.api_status, "GET", StatusData),
            ("report", self.api_report, "GET", ReportData),
            ("start", self.api_start, "POST", LiveData),
            ("stop", self.api_stop, "POST", StopData),
            ("delete_runs", self.api_delete_runs, "POST", DeleteRunsData),
            ("pending", self.api_pending, "GET", PendingData),
            ("delete_pending", self.api_delete_pending, "POST", DeletePendingData),
            ("backup_detail", self.api_backup_detail, "GET", BackupDetailData),
            ("manual_detail", self.api_manual_detail, "GET", dict),
            ("manual_candidates", self.api_manual_candidates, "GET", dict),
            ("manual_candidates_by_tmdb", self.api_manual_candidates_by_tmdb, "POST", dict),
            ("manual_preview", self.api_manual_preview, "POST", dict),
            ("manual_save", self.api_manual_save, "POST", dict),
            ("identity_detail", self.api_identity_detail, "GET", dict),
            ("identity_candidate", self.api_identity_candidate, "POST", dict),
            ("identity_preview", self.api_identity_preview, "POST", dict),
            ("identity_save", self.api_identity_save, "POST", dict),
        ]
        return [{"path": "/" + name, "endpoint": endpoint, "methods": [method], "auth": "bear", "summary": name,
                 "response_model": model}
                for name, endpoint, method, model in routes]

    def get_actions(self):
        return [{"id": "inspect", "name": "巡检 NFO 和图片", "func": self.workflow_inspect,
                 "kwargs": {"source": "workflow", "dry_run": False}},
                {"id": "repair", "name": "选择性补刮并复查", "func": self.workflow_repair, "kwargs": {}},
                {"id": "refresh_emby", "name": "刷新 Emby 并复查", "func": self.workflow_refresh, "kwargs": {}},
                {"id": "refresh_pending", "name": "重试独立 Emby 待同步队列", "func": self.workflow_refresh_pending, "kwargs": {}}]

    def _workflow(self, context, operation, **kwargs):
        try:
            with self._lifecycle_lock:
                engine = self.engine
                engine.reserve(kwargs)
            report = engine._execute_locked(operation, kwargs)
            if context.workflow_context is None:
                context.workflow_context = {}
            context.workflow_context["nfocheck"] = {"run_id": report["id"], "summary": report["summary"]}
            context.content = report["summary"]
            from app.schemas.workflow import ActionExecution
            if context.execute_history is None:
                context.execute_history = []
            context.execute_history.append(ActionExecution(action="元数据巡检", result=not report["errors"], message=report["summary"]))
            return not report["errors"], context
        except Exception as exc:
            context.content = "元数据巡检失败：" + safe_message(exc)
            return False, context

    def workflow_inspect(self, context, source="workflow", set_ids=None, dry_run=False):
        if source not in {"workflow", "configured"}:
            raise ValueError("source 仅支持 workflow 或 configured")
        files = [item.path for item in (context.fileitems or []) if item.storage == "local"] if source == "workflow" else None
        return self._workflow(context, "inspect", files=files, set_ids=set_ids, dry_run=dry_run)

    def workflow_repair(self, context):
        run_id = (context.workflow_context or {}).get("nfocheck", {}).get("run_id")
        if self.engine.store.report(run_id)["dry_run"]:
            return True, context
        return self._workflow(context, "repair", run_id=run_id)

    def workflow_refresh(self, context):
        run_id = (context.workflow_context or {}).get("nfocheck", {}).get("run_id")
        if self.engine.store.report(run_id)["dry_run"]:
            return True, context
        return self._workflow(context, "refresh", run_id=run_id)

    def workflow_refresh_pending(self, context):
        return self._workflow(context, "refresh_pending")
