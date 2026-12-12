"""Resolve one reported path / NFO discrepancy with an explicit, previewed choice."""
import hashlib
import re
import secrets
import time
from xml.dom import Node

from .core import (ROOT_TAGS, VIDEO_EXTS, Inspector, Target, applicable, digest, fingerprint, identities, identity_conflict,
                   make_confirmation, reported_identity_conflict, tmdb_ids)
from .errors import CandidateRejected, FileConflict, TaskStopped
from .manual import (NFO_LIMIT, TMDB_FIELD, Prepared, ReportAsset, children, read_asset,
                     xml_document, xml_root)
from .state import item_status

MEDIA_FIELDS = ("title", "originaltitle", "year", "premiered", "plot", "tagline")


def media_info(xml, poster=""):
    ids = identities(xml)
    result = {key: (xml.findtext(key) or "").strip() for key in MEDIA_FIELDS}
    result.update(tmdb_id=ids["tmdb"], ids=ids)
    # Only show public TMDB artwork. Never pass through arbitrary NFO URLs or API keys.
    match = re.fullmatch(r"(?:https://image\.tmdb\.org/t/p/(?:w\d+|original))?/([\w-]+\.(?:jpg|png|webp))",
                         str(poster or xml.findtext("thumb[@aspect='poster']") or ""))
    if match:
        result["poster"] = "https://image.tmdb.org/t/p/w342/" + match[1]
    return result


def checked_ids(xml):
    """Don't let a typed ID mask a different value in a compatibility field."""
    tmdb_ids(xml)
    ids = identities(xml)
    for name in ("imdb", "tvdb", "douban", "bangumi"):
        nodes = xml.findall(name + "id") + [n for n in xml.findall("uniqueid")
                                            if (n.get("type") or "").strip().lower() == name]
        if name == "imdb":
            nodes += [n for n in xml.findall("id") if (n.text or "").strip().startswith("tt")]
        values = {(n.text or "").strip() for n in nodes if (n.text or "").strip()}
        if len(values) > 1 or any(len(n) for n in nodes):
            raise CandidateRejected(f"{name.upper()} 编号存在冲突，请核对 NFO")
        if values:
            value = values.pop()
            valid = re.fullmatch(r"tt[0-9]+", value) if name == "imdb" else re.fullmatch(r"[1-9][0-9]*", value)
            if valid:
                ids[name] = value
            else:
                ids.pop(name, None)
    return ids


def patch_reason(local, candidate, path_id):
    try:
        before, after = checked_ids(local), checked_ids(candidate)
    except CandidateRejected as exc:
        return str(exc)
    for name, value in before.items():
        if name != "tmdb" and after.get(name) != value:
            return f"无法核对 {name.upper()} 编号或编号不同，请使用完整候选重建 NFO"
    if after["tmdb"] != path_id and not before.keys() & {"imdb", "tvdb", "douban", "bangumi"}:
        return "自选编号缺少其他来源 ID 交叉核对，请使用完整候选重建 NFO"
    return ""


def patch_tmdb(original, tmdb_id):
    document = xml_document(original)
    root = document.documentElement
    for field in (TMDB_FIELD, "tmdbid"):
        nodes = children(root, field)
        if not nodes:
            tag = "uniqueid" if field == TMDB_FIELD else field
            node = root.appendChild(document.createElement(tag))
            if field == TMDB_FIELD:
                node.setAttribute("type", "tmdb")
        else:
            node = nodes[0]
        for child in list(node.childNodes):
            if child.nodeType in (Node.TEXT_NODE, Node.CDATA_SECTION_NODE):
                node.removeChild(child)
        node.appendChild(document.createTextNode(tmdb_id))
    return document.toxml(encoding="utf-8")


def changes(old, new):
    def fields(xml):
        result = {key: (xml.findtext(key) or "").strip()
                  for key in (*MEDIA_FIELDS, "tmdbid", "imdbid", "tvdbid", "doubanid", "bangumiid", "id")}
        for node in xml.findall("uniqueid"):
            name = (node.get("type") or "").lower()
            result[f"uniqueid[@type='{name}']"] = (node.text or "").strip()
        return result
    before, after = fields(old), fields(new)
    order = dict.fromkeys([TMDB_FIELD, "tmdbid", *before, *after])
    return {key: {"before": before.get(key, ""), "after": after.get(key, "")}
            for key in order if before.get(key, "") != after.get(key, "")}


class IdentityReview(ReportAsset):
    def __init__(self, engine, run_id, item_id, version=None, *, read_only=True):
        super().__init__(engine, run_id, item_id, "nfo", read_only=read_only)
        self.read_only = read_only
        prior = self.previous.get("identity_confirmation") or reported_identity_conflict(self.previous)
        if not prior or self.previous.get("needs_recheck") or not self.original:
            raise FileConflict("该记录没有可确认的 TMDB 冲突，请重新巡检")
        self.xml = xml_root(self.original)
        self.pair = identity_conflict(self.target, self.xml)
        if not self.pair or prior != self.pair or (self.previous.get("local") or {}).get("ids") != identities(self.xml):
            raise FileConflict("本地媒体身份已变化，请重新巡检")
        self.current = engine.current_item(self.previous, self.inspector)
        self._check_ignored()
        self.confirmed = bool(self.current.get("identity_confirmation"))
        if not self.confirmed and not self.current.get("identity_conflict"):
            raise FileConflict("不在当前规则范围内，或另有身份冲突")
        self.version = digest([run_id, item_id, str(self.path), self.expected, self.current["signature"],
                               hashlib.sha256(self.original).hexdigest(), self.confirmed, self.config.model_dump()])
        if version is not None and version != self.version:
            raise FileConflict("文件、确认记录或规则已变化，请重新打开后核对")

    def detail(self):
        return {**self.pair, "path": str(self.path), "kind": self.target.kind, "version": self.version,
                "confirmed": self.confirmed, "local": media_info(self.xml), "backup": self.config.backup.nfo,
                "emby_mode": self.current["emby_mode"]}

    def _remember(self, key, value):
        # All endpoint calls hold the engine lock. Candidate bytes never come back from the client.
        cache = self.engine.identity_tokens
        while len(cache) >= 16:
            cache.pop(next(iter(cache)))
        token = secrets.token_hex(16)
        cache[token] = (time.monotonic() + 900, self.version, key, value)
        return token

    def _recall(self, token, key):
        record = self.engine.identity_tokens.get(token)
        if not record or record[0] < time.monotonic() or record[1:3] != (self.version, key):
            raise FileConflict("候选或预览已失效，请重新核对")
        return record[3]

    def candidate(self, tmdb_id):
        data, poster = self.engine.source.lookup_tmdb_nfo(self.target, tmdb_id, self.engine.stop)
        if not data or len(data) > NFO_LIMIT:
            raise CandidateRejected("候选 NFO 为空或超过 2 MiB")
        xml = xml_root(data)
        if xml.tag != ROOT_TAGS[self.target.kind] or checked_ids(xml).get("tmdb") != tmdb_id:
            raise CandidateRejected("MoviePilot 候选与查询的类型或 TMDB 编号不符")
        if not (xml.findtext("title") or "").strip():
            raise CandidateRejected("候选缺少标题，无法核对媒体身份")
        reason = patch_reason(self.xml, xml, self.pair["path_id"])
        return {"media": media_info(xml, poster), "token": self._remember(("candidate", tmdb_id), data),
                "can_patch": not reason, "patch_reason": reason}

    def prepare(self, choice):
        mode, selected = choice.mode, choice.tmdb_id
        if mode in {"keep", "revoke"}:
            if selected != self.pair["nfo_id"] or self.confirmed != (mode == "revoke"):
                raise FileConflict("当前确认状态与选择不符，请重新核对")
            if mode == "keep":
                checked_ids(self.xml)
            data = self.original
        else:
            if selected == self.pair["nfo_id"]:
                raise ValueError("如需沿用当前编号，请选择保留 NFO")
            self._check_shared_nfo()
            data = self._recall(choice.token, ("candidate", selected))
            if mode == "patch":
                reason = patch_reason(self.xml, xml_root(data), self.pair["path_id"])
                if reason:
                    raise CandidateRejected(reason)
                data = patch_tmdb(self.original, selected)
        if len(data) > NFO_LIMIT:
            raise CandidateRejected("保存后的 NFO 超过 2 MiB")
        xml = xml_root(data)
        self.confirmation = None
        if selected != self.pair["path_id"] and mode != "revoke":
            self.confirmation = make_confirmation(self.target, xml)
        inspector = Inspector(self.config, confirmations={self.target.key: self.confirmation})
        conflicts = inspector.conflict(self.target, xml)
        if mode != "revoke" and (conflicts or identities(xml).get("tmdb") != selected):
            raise CandidateRejected("候选与确认的媒体身份不一致")
        remaining = list(conflicts)
        for rs in self.config.rule_sets:
            if applicable(self.target, rs):
                for rule in rs.rules:
                    if rule.enabled and rule.category == "nfo":
                        hit, reasons = inspector.nfo_matches(self.target, rule, xml, "", candidate=True)
                        if hit:
                            remaining.extend(reasons)
        self.mode, self.selected = mode, selected
        self.saved_hash = hashlib.sha256(data).hexdigest()
        self.preview_key = (mode, selected, choice.token, self.saved_hash)
        return Prepared(data, changes(self.xml, xml), list(dict.fromkeys(remaining)))

    def _check_shared_nfo(self):
        # A movie.nfo or folder-name NFO may be the fallback for several movies.
        if self.target.kind == "movie":
            for sibling in self.target.directory().iterdir():
                if (sibling.suffix.lower() in VIDEO_EXTS and str(sibling) != self.target.media
                        and sibling.is_file() and Target(str(sibling), "movie", self.target.root, str(sibling)).nfo() == self.path):
                    raise FileConflict("其他媒体也在使用这份 NFO，请先为各文件分别提供同名 NFO")

    def preview(self, prepared):
        messages = {"keep": "仅记录选择，不改文件，也不刷新 Emby。",
                    "revoke": "撤销后这条记录会重新显示为待人工处理，文件保持原样。",
                    "patch": "只修正本地 TMDB 编号，保留其他字段，不触发 Emby 刷新。"}
        if self.current["emby_mode"] == "off":
            sync = "当前规则已关闭 Emby 联动。"
        elif not self.config.emby_servers:
            sync = "尚未配置 Emby 服务，保存后将进入待同步。"
        else:
            sync = "保存后按设置同步 Emby，身份冲突时暂停刷新。"
        message = messages.get(self.mode, "将用 MoviePilot 候选替换整份 NFO，包括未列出的字段。" + sync)
        if self.confirmation and self.mode != "keep":
            message += "所选编号与路径不同，插件会记住本次选择。"
        return {"fields": prepared.diff, "remaining_reasons": prepared.remaining, "message": message,
                "preview_token": self._remember(self.preview_key, True),
                "backup": self.config.backup.nfo and prepared.data != self.original}

    def save(self, prepared, preview_token):
        if self.read_only:
            raise ValueError("保存时需要完整的运行记录")
        self._recall(preview_token, self.preview_key)
        engine, report = self.engine, self.report
        if not engine.config.enabled or engine.stop.is_set():
            raise TaskStopped()
        self._check_destination()
        if (self.target.nfo() != self.path or fingerprint(self.path) != self.expected or
                read_asset(self.path, NFO_LIMIT) != self.original or
                any(fingerprint(p) != sig for p, sig in self.current["files"].items())):
            raise FileConflict("文件已变化，请重新核对")
        if not self.current["stable"]:
            raise FileConflict("媒体或旁挂文件仍在变化，请等待文件稳定后再保存")
        engine.identity_tokens.pop(preview_token)
        changed, backup = False, None
        if prepared.data != self.original:
            # Protect the operator's chosen ID. Other generated fields remain eligible for later repairs.
            protected = {TMDB_FIELD: {"after": self.selected}}
            backup, changed = self._commit(Prepared(prepared.data, protected, []), self.saved_hash)
        confirmations = self.inspector.confirmations
        if self.confirmation:
            confirmations[self.target.key] = self.confirmation
        else:
            confirmations.pop(self.target.key, None)
        engine.store.write("identity_confirmations", confirmations)
        if changed:
            engine.translation.restored(self.path)
            if hasattr(engine.source, "begin_run"):
                engine.source.begin_run()
        self.inspector.invalidate(self.path)
        fresh = self.inspector.inspect(self.target)
        if not fresh or read_asset(self.path, NFO_LIMIT) != prepared.data:
            raise FileConflict("复查时文件或目录已变化，请重新巡检")
        remaining = list(dict.fromkeys([*fresh["conflicts"], *(r for h in fresh["hits"] for r in h["reasons"])]))
        message = {"keep": "已确认保留 NFO 编号", "revoke": "已撤销确认，恢复待人工处理",
                   "patch": "已修正本地 TMDB 编号", "replace": "已按候选重建 NFO"}[self.mode]
        keys = set()
        if changed:
            result = {"manual": True, "status": "repaired", "path": str(self.path), "backup_id": backup,
                      "version": self.saved_hash, "file_signature": fingerprint(self.path),
                      "attempted_at": time.time(), "message": message,
                      "details": {"remaining_reasons": remaining, "identity": {**self.pair, "selected": self.selected}}}
            if self.mode == "patch":
                result["changed_fields"] = list(prepared.diff)
            fresh["results"]["nfo"] = result
            fresh["stable"] = all(p == str(self.path) or sig is None or
                                  time.time() - sig[0] / 1e9 >= self.config.stable_seconds
                                  for p, sig in fresh["files"].items())
            report["dry_run"] = False
            if self.mode == "replace" and not fresh["conflicts"] and fresh["emby_mode"] != "off":
                scoped = {**fresh, "emby_mode": "changed"}
                keys = engine.queue_sync(scoped, report, self.config, manual_asset="nfo")
                fresh["sync"] = scoped["sync"]
            engine.store.prune_backups(self.config.backup)
        else:
            fresh["results"] = self.previous.get("results", {})
            fresh["sync"] = self.previous.get("sync", [])
        fresh["conflict_set_ids"] = self.current.get("conflict_set_ids", [])
        fresh["status"] = item_status(fresh)
        report["items"][self.index] = fresh
        reason = report.get("exit_reason") or "completed"
        engine.done(report, "completed" if changed and reason == "inspected" else reason)
        return {"changed": changed, "status": fresh["status"], "backup_id": backup, "tmdb_id": self.selected,
                "sync": fresh["sync"], "remaining_reasons": remaining, "message": message, "_queued_keys": keys}
