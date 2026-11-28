# Straw Denim · Clothing Marketplace

Straw Denim is an online marketplace for clothing, shoes and accessories. Many sellers publish their products, and buyers search, save favorites, fill a cart and check out. The catalog has **17,000 products**.

The project runs on **Flask (Python)** and **AWS** for the AWS Academy course. It uses a layered architecture with three databases.

---

## Features

**Buyers**
- Search the catalog and filter by category, price, size, color and rating
- Product pages with sizes, colors, reviews and related items
- Favorites, shopping cart and checkout (card, bank transfer or cash)
- Order history with a status timeline and printable invoices

**Sellers**
- Create, edit and delete their own products, with optional photos
- Dashboard with sales charts, best-selling products and low-stock alerts

**Administrators**
- Manage users and categories
- Update order status: paid, shipped, delivered or cancelled

---

## Architecture

The code follows four layers. Each layer only talks to the one below it:

```
View  ->  Services  ->  Interfaces  ->  Implementation
```

| Layer | Folder | Responsibility |
| --- | --- | --- |
| View | `View/` | Flask routes, HTML templates, CSS and JavaScript |
| Services | `Services/` | Entry points that the View calls |
| Interfaces | `Interfaces/` | Contracts and DTOs that validate every input |
| Implementation | `Implementation/` | Business rules and data access |

### Data storage

| Store | Used for |
| --- | --- |
| Amazon DynamoDB (single-table design) | Users, products and stock, carts, favorites |
| Amazon RDS MySQL | Orders, payments, shipping, invoices and status history |
| Amazon RDS PostgreSQL | Categories, sellers, reviews and sales analytics |
| Amazon S3 | Product photos |

The web app reaches DynamoDB and S3 only through **Amazon API Gateway** and an **AWS Lambda** function. It connects to the relational databases directly.

### Business logic

- **Atomic transactions** in DynamoDB reserve and release stock for every product in an order at once, with no race conditions.
- **Stored procedures and functions** in MySQL and PostgreSQL create orders, cancel orders and build sales history.

---

## Security

- Passwords hashed with **Argon2id**
- Card payments **tokenized**: full card numbers and CVV are never stored
- Signed, short-lived **JWT** tokens with read/write scopes between the web app and the API
- **Role-based access control** for buyers, sellers and administrators
- **CSRF** protection on every form and a strict **Content Security Policy**
- Parameterized SQL only (no SQL injection)
- Uploaded photos are validated and re-encoded, and their metadata is removed
- API rate limiting and encrypted database storage
- No credentials in the source code: all settings come from a local `.env` file that is never committed

---

## Project structure

```
View/            Web layer: Flask routes, templates, styles and scripts
Services/        Service layer, including the Lambda entry point
Interfaces/      Contracts and DTOs
Implementation/  Business rules and repositories
database/        SQL scripts (tables, stored procedures, initial data) and the DynamoDB schema
scripts/         Data loading, database checks and deployment tools
lambda_deploy/   Single-file Lambda generated from the layers
docs/            Diagrams, API specification and guides
tests/           Automated tests (pytest)
```

---

## Getting started

### Requirements

- Python 3.13 or newer
- Git

### Install

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
```

### Run in demo mode (no AWS needed)

Demo mode keeps all data in memory, and nothing is saved.

```bash
# Git Bash / macOS / Linux
MARKETPLACE_ENV_FILE=none python View/MainViews/PY/app.py
```

```powershell
# PowerShell
$env:MARKETPLACE_ENV_FILE = "none"
python View/MainViews/PY/app.py
```

Then open http://127.0.0.1:5000

### Run with the real databases

1. Copy `.env.example` to `.env` and fill in your own values.
2. Start the AWS resources.
3. Run `python View/MainViews/PY/app.py`.

> Never commit the `.env` file. It is already listed in `.gitignore`.

---

## Tests

```bash
python -m pytest -q
```

The tests use an in-memory DynamoDB double and SQLite copies of the SQL schemas, so they never touch AWS.

---

## Documentation

The `docs/` folder contains:

- Entity-relationship diagram
- AWS architecture diagram
- OpenAPI specification
- Step-by-step guides for the databases, deployment and stored procedures

---

## Team

| Member | Area |
| --- | --- |
| Name 1 | Configuration and web layer |
| Name 2 | Interfaces and services |
| Name 3 | Business rules and data access |
| Name 4 | Databases, scripts, documentation and AWS |

AWS Academy · Project B (Marketplace)