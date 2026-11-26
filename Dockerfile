# MOC 测试平台 API 服务镜像
# 基础镜像与平台 pyc 版本保持一致（Python 3.9）
FROM python:3.9-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    DB_PATH=/app/data/test.db \
    LOG_DIR=/app/logs

WORKDIR /app

# 只装 API 依赖，不动平台主链
COPY requirements-api.txt ./
RUN pip install --no-cache-dir -r requirements-api.txt

# 平台代码（含 config/env、MOC*_FCT 用例、tool/、Log/、util/）
COPY . .

# 非 root 运行；数据卷与日志卷目录预建并授权
RUN useradd -m -u 1000 appuser \
 && mkdir -p /app/data /app/logs /app/data/api_env \
 && chown -R appuser:appuser /app/data /app/logs
USER appuser

EXPOSE 8000

# slim 镜像没有 curl，用 python 自身探活
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).status==200 else 1)"

CMD ["uvicorn", "app:app", "--host", "0.0.0.0", "--port", "8000"]
