FROM python:3.12-slim
WORKDIR /app
COPY constraints.txt .
RUN pip install --no-cache-dir -c constraints.txt pydantic
COPY usersense/ /app/usersense/
COPY event_client.py /app/
