"""Tiny demo backend that sits behind the gateway."""
from fastapi import FastAPI

app = FastAPI()


@app.get("/{path:path}")
async def echo(path: str):
    return {"upstream": True, "path": path}
