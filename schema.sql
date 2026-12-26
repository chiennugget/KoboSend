CREATE TABLE books (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    author TEXT,
    filename TEXT UNIQUE NOT NULL,
    file_hash TEXT UNIQUE NOT NULL,
    uploaded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE devices (
    id INTEGER PRIMARY KEY,
    token_hash TEXT UNIQUE NOT NULL,
    device_name TEXT NOT NULL,
    device_type TEXT NOT NULL DEFAULT 'kobo'
);

CREATE TABLE transfers (
    id INTEGER PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    expires_at TEXT NOT NULL DEFAULT (datetime('now', '+15 minutes'))
);
