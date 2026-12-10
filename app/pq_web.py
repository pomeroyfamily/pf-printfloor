"""HTTP routes for the Print Queue tab (/api/pq/...). See printqueue.py."""
from __future__ import annotations

import asyncio
from typing import Any, Callable, Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import Response

from . import config
from .printqueue import PQError, PrintQueue, cached_plate_image, first_3mf, image_type, plate_image


def register(app: FastAPI, mgr: Callable[[Request], Any]) -> None:
    def pq(request: Request) -> PrintQueue:
        return mgr(request).pq

    def changed(request: Request) -> None:
        mgr(request)._broadcast({"type": "pq"})

    def run(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except PQError as e:
            raise HTTPException(400, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, "not found") from e
        except (TypeError, ValueError) as e:
            raise HTTPException(400, f"bad value: {e}") from e

    def board(request: Request) -> dict:
        return pq(request).board(mgr(request).printers())

    @app.get("/api/pq/board")
    async def pq_board(request: Request):
        return board(request)

    @app.put("/api/pq/settings")
    async def pq_settings(request: Request, body: dict):
        out = run(pq(request).set_settings, enabled=body.get("enabled"), locations=body.get("locations"),
                  done_days=body.get("done_days"), card_defaults=body.get("card_defaults"),
                  image_check_min=body.get("image_check_min"), show_inbox=body.get("show_inbox"))
        changed(request)
        return out

    # ---- categories
    @app.put("/api/pq/categories")
    async def pq_categories(request: Request, body: dict):
        out = run(pq(request).set_categories, body.get("categories") or [], body.get("moves"))
        changed(request)
        return out

    @app.put("/api/pq/categories/{cid}/view")
    async def pq_view(request: Request, cid: str, body: dict):
        run(pq(request).set_view, cid, body.get("sort") or "manual", body.get("filter") or {})
        changed(request)
        return {"ok": True}

    @app.put("/api/pq/categories/{cid}/order")
    async def pq_cat_order(request: Request, cid: str, body: dict):
        run(pq(request).order_category, cid, body.get("ids") or [])
        changed(request)
        return {"ok": True}

    # ---- printers
    @app.post("/api/pq/printers")
    async def pq_add_printer(request: Request, body: dict):
        pid = body.get("printer_id")
        if not mgr(request).store.get(pid):
            raise HTTPException(404, "printer not found")
        pq(request).add_printer(pid)
        st = mgr(request).status.get(pid)
        if st:
            pq(request).observe(st)
        changed(request)
        return {"ok": True}

    @app.patch("/api/pq/printers/{pid}")
    async def pq_set_printer(request: Request, pid: str, body: dict):
        run(pq(request).set_printer, pid, **{k: body[k] for k in ("toolheads", "slots", "size") if k in body})
        changed(request)
        return {"ok": True}

    @app.delete("/api/pq/printers/{pid}", status_code=204)
    async def pq_remove_printer(request: Request, pid: str):
        pq(request).remove_printer(pid)
        changed(request)
        return Response(status_code=204)

    @app.put("/api/pq/printers/{pid}/lineup")
    async def pq_lineup(request: Request, pid: str, body: dict):
        run(pq(request).order_lineup, pid, body.get("ids") or [])
        changed(request)
        return {"ok": True}

    # ---- tickets
    @app.post("/api/pq/tickets", status_code=201)
    async def pq_create(request: Request, body: dict):
        out = run(pq(request).create, body)
        changed(request)
        return out

    @app.patch("/api/pq/tickets/{tid}")
    async def pq_edit(request: Request, tid: int, body: dict):
        out = run(pq(request).edit, tid, body)
        changed(request)
        return out

    @app.post("/api/pq/tickets/{tid}/duplicate-plates")
    async def pq_dup_plates(request: Request, tid: int):
        out = run(pq(request).duplicate_plates, tid)
        changed(request)
        return out

    @app.post("/api/pq/tickets/{tid}/duplicate", status_code=201)
    async def pq_dup(request: Request, tid: int):
        out = run(pq(request).duplicate, tid)
        changed(request)
        return out

    @app.delete("/api/pq/tickets/{tid}", status_code=204)
    async def pq_delete(request: Request, tid: int):
        run(pq(request).delete, tid)
        changed(request)
        return Response(status_code=204)

    @app.post("/api/pq/tickets/{tid}/undo")
    async def pq_undo(request: Request, tid: int):
        out = run(pq(request).undelete, tid)
        changed(request)
        return out

    @app.post("/api/pq/tickets/{tid}/assign")
    async def pq_assign(request: Request, tid: int, body: dict):
        out = run(pq(request).assign, tid, body.get("printer_id"))
        changed(request)
        return out

    @app.post("/api/pq/tickets/{tid}/done")
    async def pq_done(request: Request, tid: int):
        out = run(pq(request).mark_done, tid)
        changed(request)
        return out

    @app.get("/api/pq/customers")
    async def pq_customers(request: Request):
        return pq(request).customers()

    @app.get("/api/pq/customers/{cid}")
    async def pq_customer(request: Request, cid: int):
        return run(pq(request).customer, cid)

    @app.post("/api/pq/customers")
    async def pq_customer_new(request: Request, body: dict):
        out = run(pq(request).save_customer, None, body)
        changed(request)
        return out

    @app.patch("/api/pq/customers/{cid}")
    async def pq_customer_edit(request: Request, cid: int, body: dict):
        out = run(pq(request).save_customer, cid, body)
        changed(request)
        return out

    @app.post("/api/pq/tickets/{tid}/clear-fail")
    async def pq_clear_fail(request: Request, tid: int):
        out = run(pq(request).clear_fail, tid)
        changed(request)
        return out

    @app.post("/api/pq/tickets/{tid}/requeue")
    async def pq_requeue(request: Request, tid: int):
        out = run(pq(request).requeue, tid)
        changed(request)
        return out

    @app.get("/api/pq/tickets/{tid}/image")
    async def pq_ticket_image(request: Request, tid: int):
        t = run(pq(request).ticket, tid)
        src = pq(request).image_path(t)
        data = plate_image(*src) if src else None
        if not data:
            raise HTTPException(404, "no picture")
        # the URL carries the file's version (?v=), so a changed file is a new URL: cache the old one for good
        cache = "private, max-age=31536000, immutable" if request.query_params.get("v") else "private, max-age=300"
        return Response(data, media_type=image_type(data), headers={"Cache-Control": cache})

    # ---- files
    @app.get("/api/pq/browse")
    async def pq_browse(request: Request, loc: Optional[str] = None, path: str = "", kinds: str = "models"):
        return run(pq(request).browse, loc, path, kinds)

    @app.post("/api/pq/fileinfo")
    async def pq_fileinfo(request: Request, body: dict):
        return run(pq(request).file_info, body.get("loc"), body.get("path"), body.get("pasted"))

    @app.get("/api/pq/image")
    async def pq_image(request: Request, loc: str, path: str = "", plate: Optional[int] = None,
                       v: Optional[str] = None):
        p = run(pq(request).resolve, loc, path)
        if p.is_dir():
            p, plate = first_3mf(p), None
        if not p or p.suffix.lower() != ".3mf":
            raise HTTPException(404, "no picture")
        data = await asyncio.to_thread(cached_plate_image, p, plate, config.THUMB_DIR / "pq-browse")
        if not data:
            raise HTTPException(404, "no picture")
        # Browse asks with the file's version (?v=): that exact picture never changes, so the browser keeps it.
        cache = "private, max-age=604800, immutable" if v else "private, max-age=300"
        return Response(data, media_type=image_type(data), headers={"Cache-Control": cache})

    # ---- inbox / done / archive
    @app.get("/api/pq/inbox")
    async def pq_inbox(request: Request):
        return pq(request).inbox()

    @app.post("/api/pq/inbox/{iid}")
    async def pq_inbox_resolve(request: Request, iid: int, body: dict):
        q, action = pq(request), body.get("action")
        if action == "link":
            out = run(q.inbox_link, iid, int(body.get("ticket_id") or 0))
        elif action == "new":
            out = run(q.inbox_new, iid, body.get("category_id"))
        elif action == "dismiss":
            out = run(q.inbox_dismiss, iid)
        else:
            raise HTTPException(400, "action must be link, new or dismiss")
        changed(request)
        return out or {"ok": True}

    @app.get("/api/pq/archive")
    async def pq_archive(request: Request, before: Optional[str] = None):
        return pq(request).done(archive=True, before=before)
