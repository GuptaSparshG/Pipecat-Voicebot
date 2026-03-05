# Use Python 3.11 slim image
FROM python:3.11-slim

# Set working directory
WORKDIR /app

# Copy requirements and install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy the server code
COPY . .

# Expose the port (default 7860)
EXPOSE 7860

# Set environment variables (can be overridden)
ENV SERVER_HOST=0.0.0.0
ENV SERVER_PORT=7860

# Run the server
CMD ["python", "server.py"]