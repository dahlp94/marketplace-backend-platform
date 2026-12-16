# Marketplace Backend Platform

A production-oriented backend for a multi-seller e-commerce marketplace.

## Project Overview

Marketplace Backend Platform is designed to support transactional e-commerce operations, including customer and seller management, product catalogs, inventory reservation, shopping carts, order processing, simulated payments, and fulfillment.

The project emphasizes transactional correctness, concurrency control, API security, reliability, automated testing, and performance engineering.

## Architecture

The application follows a modular monolith architecture, with PostgreSQL planned as the authoritative transactional database.

## Technology Stack

### Current

- Python 3.13
- uv
- Git

### Planned

- FastAPI
- SQLAlchemy
- PostgreSQL
- Alembic
- Redis
- Celery
- RabbitMQ
- Docker
- GitHub Actions
- AWS
- Terraform

## Development Setup

Prerequisites:

- Git
- uv
- Python 3.13, managed through uv

```bash
uv python install 3.13
uv sync --locked
```

Verify package installation:

```bash
uv run --locked python -c "import marketplace; print(marketplace.__file__)"
```

## Development Status

Phase 1: Backend Foundations

The project is under active development. Marketplace functionality, transactional APIs, authentication, and database integration have not yet been implemented.

## Related Project

This project builds upon domain knowledge developed in [Marketplace Operations Analytics](https://github.com/dahlp94/marketplace-operations-analytics).

Historical Olist data will be kept separate from application-generated transactional records. Synthetic marketplace data will be explicitly documented.