CREATE TABLE IF NOT EXISTS users (
    username      TEXT PRIMARY KEY,
    password_hash TEXT NOT NULL,
    salt          TEXT NOT NULL,
    uuid          TEXT NOT NULL UNIQUE,
    created_at    INTEGER NOT NULL
);
