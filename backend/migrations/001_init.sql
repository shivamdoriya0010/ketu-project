CREATE TABLE staff_users (
    id            SERIAL PRIMARY KEY,
    email         TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    role          TEXT NOT NULL CHECK (role IN ('SUPPORT', 'WAREHOUSE', 'ADMIN')),
    is_active     BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE orders (
    id                   BIGINT PRIMARY KEY,
    name                 TEXT NOT NULL,
    phone                TEXT NOT NULL,
    email                TEXT,
    created_at           TIMESTAMPTZ,
    delivered_at         TIMESTAMPTZ,
    razorpay_payment_id  TEXT,
    province_code        TEXT,
    city                 TEXT,
    zip                  TEXT,
    updated_at           TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX orders_phone_idx ON orders (phone);

CREATE TABLE order_lines (
    order_id             BIGINT NOT NULL REFERENCES orders (id) ON DELETE CASCADE,
    line_item_id         BIGINT NOT NULL,
    position             INTEGER NOT NULL DEFAULT 0,
    sku                  TEXT NOT NULL DEFAULT '',
    title                TEXT NOT NULL DEFAULT '',
    product_type         TEXT NOT NULL DEFAULT '',
    quantity             INTEGER NOT NULL CHECK (quantity > 0),
    price_paise          BIGINT NOT NULL CHECK (price_paise >= 0),
    total_discount_paise BIGINT NOT NULL DEFAULT 0 CHECK (total_discount_paise >= 0),
    PRIMARY KEY (order_id, line_item_id)
);

-- One row per Shopify delivery id: makes webhook retries side-effect free.
CREATE TABLE webhook_events (
    webhook_id  TEXT PRIMARY KEY,
    order_id    BIGINT NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE otp_codes (
    phone        TEXT PRIMARY KEY,
    code_hash    TEXT NOT NULL,
    expires_at   TIMESTAMPTZ NOT NULL,
    attempts     INTEGER NOT NULL DEFAULT 0,
    last_sent_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE tickets (
    id                  BIGSERIAL PRIMARY KEY,
    order_id            BIGINT NOT NULL REFERENCES orders (id),
    type                TEXT NOT NULL CHECK (type = 'RETURN'),
    reason              TEXT NOT NULL,
    status              TEXT NOT NULL CHECK (status IN ('LODGED', 'WAREHOUSE_PENDING', 'TO_BE_REFUNDED', 'CLOSED', 'REJECTED')),
    note                TEXT,
    refund_amount_paise BIGINT NOT NULL,
    refund              JSONB NOT NULL,
    refund_id           TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT date_trunc('second', now()),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT date_trunc('second', now())
);
CREATE INDEX tickets_order_idx ON tickets (order_id);
CREATE INDEX tickets_status_idx ON tickets (status);
CREATE INDEX tickets_created_idx ON tickets (created_at DESC, id DESC);

CREATE TABLE ticket_items (
    ticket_id    BIGINT NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
    line_item_id BIGINT NOT NULL,
    position     INTEGER NOT NULL DEFAULT 0,
    quantity     INTEGER NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (ticket_id, line_item_id)
);

CREATE TABLE ticket_events (
    id          BIGSERIAL PRIMARY KEY,
    ticket_id   BIGINT NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
    from_status TEXT,
    to_status   TEXT NOT NULL,
    actor       TEXT NOT NULL,
    note        TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT date_trunc('second', now())
);
CREATE INDEX ticket_events_ticket_idx ON ticket_events (ticket_id, id);

-- Idempotency-Key store. `scope` = 'ticket:<customer phone>' or 'refund:<ticket id>'.
CREATE TABLE idempotency_keys (
    scope        TEXT NOT NULL,
    key          TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    ticket_id    BIGINT,
    status_code  INTEGER NOT NULL,
    response     JSONB NOT NULL,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (scope, key)
);
