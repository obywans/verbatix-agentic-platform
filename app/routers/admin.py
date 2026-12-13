from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import mcp_client
from app.db import get_db
from app.deps import ADMIN, ANY, current_user, require
from app.models import AuditLog, McpServer, Tool, User
from app.schemas import LoginIn, McpIn, McpOut, ToolOut, ToolPatch, UserIn, UserOut
from app.security import create_token, hash_password, verify_password

router = APIRouter(prefix="/api")


@router.post("/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not verify_password(body.password, user.password_hash if user else None):
        raise HTTPException(401, "invalid credentials")
    return {"access_token": create_token(user.id, user.role), "token_type": "bearer", "role": user.role}


@router.get("/auth/me", response_model=UserOut)
def me(user: User = Depends(current_user)):
    return user


@router.post("/users", response_model=UserOut, status_code=201)
def create_user(body: UserIn, db: Session = Depends(get_db), admin: User = Depends(require(*ADMIN))):
    user = User(email=body.email.lower(), password_hash=hash_password(body.password), role=body.role)
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "email already registered") from None
    db.add(AuditLog(user_id=admin.id, action="user_created", target=f"user:{user.id}", detail={"role": user.role}))
    db.commit()
    return user


@router.get("/users", response_model=list[UserOut])
def list_users(db: Session = Depends(get_db), _: User = Depends(require(*ADMIN))):
    return db.scalars(select(User).order_by(User.id)).all()


@router.get("/tools", response_model=list[ToolOut])
def list_tools(db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    return db.scalars(select(Tool).order_by(Tool.name)).all()


@router.patch("/tools/{name}", response_model=ToolOut)
def patch_tool(name: str, body: ToolPatch, db: Session = Depends(get_db), admin: User = Depends(require(*ADMIN))):
    tool = db.get(Tool, name)
    if tool is None:
        raise HTTPException(404, "tool not found")
    tool.requires_approval = body.requires_approval
    db.add(AuditLog(user_id=admin.id, action="tool_requires_approval", target=f"tool:{name}", detail={"value": body.requires_approval}))
    db.commit()
    return tool


@router.post("/mcp-servers", response_model=McpOut, status_code=201)
def add_mcp(body: McpIn, db: Session = Depends(get_db), admin: User = Depends(require(*ADMIN))):
    try:
        mcp_client.check_command(body.command)
    except mcp_client.McpError as e:
        raise HTTPException(422, str(e)) from None
    srv = McpServer(name=body.name, command=body.command, args=body.args)
    db.add(srv)
    try:
        db.flush()
    except IntegrityError:
        raise HTTPException(409, "MCP server name already exists") from None
    db.add(AuditLog(user_id=admin.id, action="mcp_server_added", target=f"mcp:{srv.name}", detail={"command": body.command, "args": body.args}))
    db.commit()
    return srv


@router.get("/mcp-servers", response_model=list[McpOut])
def list_mcp(db: Session = Depends(get_db), _: User = Depends(require(*ANY))):
    return db.scalars(select(McpServer).order_by(McpServer.id)).all()


@router.delete("/mcp-servers/{server_id}", status_code=204)
def delete_mcp(server_id: int, db: Session = Depends(get_db), admin: User = Depends(require(*ADMIN))):
    srv = db.get(McpServer, server_id)
    if srv is None:
        raise HTTPException(404, "MCP server not found")
    db.delete(srv)
    db.add(AuditLog(user_id=admin.id, action="mcp_server_deleted", target=f"mcp:{srv.name}", detail={}))
    db.commit()


@router.post("/mcp-servers/{server_id}/discover", response_model=list[ToolOut])
def discover(server_id: int, db: Session = Depends(get_db), admin: User = Depends(require(*ADMIN))):
    """Starts the server, lists its tools and stores them as '<server>__<tool>' (new tools default to requires_approval=true)."""
    srv = db.get(McpServer, server_id)
    if srv is None:
        raise HTTPException(404, "MCP server not found")
    try:
        found = mcp_client.list_tools(srv)
    except mcp_client.McpError as e:
        raise HTTPException(502, str(e)) from None
    out = []
    for t in found:
        full = f"{srv.name}__{t['name']}"
        if len(full) > 64 or not all(ch.isalnum() or ch in "_-" for ch in full):
            continue  # name would be rejected by LLM tool-calling APIs
        row = db.get(Tool, full)
        if row is None:
            row = Tool(name=full, kind="mcp", mcp_server_id=srv.id, remote_name=t["name"], requires_approval=True, description="", input_schema={})
            db.add(row)
        row.description, row.input_schema = t["description"] or f"MCP tool {t['name']}", t["input_schema"]
        out.append(row)
    db.add(AuditLog(user_id=admin.id, action="mcp_discover", target=f"mcp:{srv.name}", detail={"tools": [r.name for r in out]}))
    db.commit()
    return out
