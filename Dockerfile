FROM python:3.11-slim

# 直接进入 fastapi 目录
WORKDIR /app

# 拷贝依赖并安装
COPY fastapi/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

# 直接把 fastapi 文件夹里的内容拷到 /app
COPY fastapi/ .

EXPOSE 8000

# 注意这里改成了 main:app
CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]