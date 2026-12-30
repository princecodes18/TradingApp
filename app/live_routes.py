from flask import Blueprint,abort
bp=Blueprint("live",__name__)
@bp.post("/api/lab/live")
def blocked():
    abort(403)
