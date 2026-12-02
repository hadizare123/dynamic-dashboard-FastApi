from app.local_settings import load_local_settings

load_local_settings()

from app.modules.documents.router import router as documents_router
from fastapi import FastAPI, Depends
from app.api.v1.auth import router as auth_router, current_user, csrf_check, ALLOWED_ORIGINS
from app.api.v1.users import router as users_router
from fastapi.middleware.cors import CORSMiddleware
from app.api.v1.dashboards import router as dashboards_router
from app.api.v1.dashboard_queries import router as queries_router  # روتر جدیدی که ساختیم

app = FastAPI(title="Dynamic Dashboard API", version="1.0.0")

# حل مشکل CORS برای فرانت‌ند Vite
app.add_middleware(
    CORSMiddleware,
    allow_origins=list(ALLOWED_ORIGINS),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 1. ثبت روترهای داشبورد (بدون prefix)
app.include_router(auth_router)
app.include_router(users_router)
app.include_router(documents_router)
app.include_router(dashboards_router, dependencies=[Depends(current_user), Depends(csrf_check)])

# 2. ثبت روتر مدیریت کوئری‌ها (با prefix مشخص برای جدا شدن از سایر APIها)
app.include_router(queries_router, dependencies=[Depends(current_user), Depends(csrf_check)])

@app.get("/")
def root():
    return {"message": "Python Backend is Running!"}
