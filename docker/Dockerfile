FROM python:3.11-slim

# System deps: poppler for pdftotext, tesseract for OCR
RUN apt-get update && apt-get install -y --no-install-recommends \
    poppler-utils \
    tesseract-ocr \
    libgl1 \
    libglib2.0-0 \
    curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# Install Python deps first (cached layer)
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && pip install --no-cache-dir openpyxl

# Copy source
COPY . .

# Non-root user for security
RUN useradd -m -u 1001 cnstruct && chown -R cnstruct:cnstruct /app
USER cnstruct

EXPOSE 8081

CMD ["python", "-m", "src.cli", "serve", "--host", "0.0.0.0", "--port", "8081"]
