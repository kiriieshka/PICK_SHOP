CREATE TABLE IF NOT EXISTS orders (
    id BIGSERIAL PRIMARY KEY,
    telegram_id BIGINT NOT NULL,
    username VARCHAR(255),
    product VARCHAR(30) NOT NULL,
    amount NUMERIC(10,2) NOT NULL,
    status VARCHAR(40) NOT NULL,
    payment_id VARCHAR(100) UNIQUE,
    full_name VARCHAR(255),
    address TEXT,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    paid_at TIMESTAMP NULL,
    details_received_at TIMESTAMP NULL
);

CREATE TABLE IF NOT EXISTS activation_codes (
    id BIGSERIAL PRIMARY KEY,
    code VARCHAR(10) UNIQUE NOT NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'available',
    order_id BIGINT NULL,
    buyer_telegram_id BIGINT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    issued_at TIMESTAMP NULL,
    activated_at TIMESTAMP NULL
);

CREATE TABLE IF NOT EXISTS activated_users (
    telegram_id BIGINT PRIMARY KEY,
    activated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);


-- Free subscriber materials (isolated from orders and keys).
CREATE TABLE IF NOT EXISTS pick_shop_bonus (
        bot_id BIGINT NOT NULL,
        chat_id BIGINT NOT NULL,
        file_id TEXT NOT NULL,
        file_name TEXT NOT NULL,
        invite_link TEXT NOT NULL,
        version BIGINT NOT NULL,
        PRIMARY KEY (bot_id, chat_id)
    );

CREATE TABLE IF NOT EXISTS pick_shop_bonus_recipients (
        bot_id BIGINT NOT NULL,
        chat_id BIGINT NOT NULL,
        user_id BIGINT NOT NULL,
        requested INTEGER NOT NULL DEFAULT 0,
        last_version BIGINT NOT NULL DEFAULT 0,
        PRIMARY KEY (bot_id, chat_id, user_id)
    );
