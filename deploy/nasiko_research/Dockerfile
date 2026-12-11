FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY AgentCard.json ./
COPY src/ ./src/
COPY careerflow/ ./careerflow/
RUN useradd --uid 10001 --create-home researcher
USER 10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "src.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
