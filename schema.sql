-- app.py runs this file every time it starts, so each table is only created if it's missing

-- One row per code shown on a Kobo
CREATE TABLE IF NOT EXISTS transfers (
    id INTEGER PRIMARY KEY,
    code TEXT UNIQUE NOT NULL,
    expires_at TEXT NOT NULL DEFAULT (datetime('now', '+15 minutes'))
);

-- The books sent to each code. original_name is what the Kobo downloads the book as;
-- stored_name is the random name of the file in uploads/
CREATE TABLE IF NOT EXISTS sent_books (
    id INTEGER PRIMARY KEY,
    title TEXT NOT NULL,
    original_name TEXT NOT NULL,
    stored_name TEXT UNIQUE NOT NULL,
    transfer_id INTEGER NOT NULL REFERENCES transfers(id)
);

-- Wrong codes entered in the last 15 minutes, to stop people guessing
CREATE TABLE IF NOT EXISTS wrong_guesses (
    id INTEGER PRIMARY KEY,
    ip TEXT NOT NULL,
    guessed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
