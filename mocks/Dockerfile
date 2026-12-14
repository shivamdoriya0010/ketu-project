FROM python:3.12-slim
WORKDIR /mocks
COPY mock_server.py .
EXPOSE 9100
CMD ["python", "mock_server.py", "--port", "9100"]
