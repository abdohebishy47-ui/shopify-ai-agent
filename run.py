import os
import uvicorn
from src.config import settings

if __name__ == "__main__":
    debug_mode = os.getenv("DEBUG", "false").strip().lower() in ("1", "true", "yes")
    print("=" * 60)
    print(f"🚀 بدء تشغيل مساعد الذكاء الاصطناعي لمتجر الهدى ({settings.clean_store_domain()})")
    print(f"🌐 لوحة التحكم متاحة على: http://{settings.HOST}:{settings.PORT}")
    print("=" * 60)
    uvicorn.run("src.main:app", host=settings.HOST, port=settings.PORT, reload=debug_mode)
