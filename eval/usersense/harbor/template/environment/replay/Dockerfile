FROM python:3.12-slim
WORKDIR /service
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && mkdir /trial
COPY . .
CMD ["python", "service.py"]
