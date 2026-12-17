-- The anonymous daily install count from Smara for Windows (Settings → Help → Count this install). The install id is a
-- random number the app made on its PC: not linked to an account, a person, a PC name or an address. No address is kept.
CREATE TABLE IF NOT EXISTS desktop_installs (
    install_id text PRIMARY KEY,
    first_seen date NOT NULL DEFAULT current_date,
    last_seen  date NOT NULL DEFAULT current_date,
    version    text NOT NULL,
    channel    text NOT NULL
);
CREATE TABLE IF NOT EXISTS desktop_install_days (
    day        date NOT NULL,
    install_id text NOT NULL,
    version    text NOT NULL,
    channel    text NOT NULL,
    PRIMARY KEY (day, install_id)
);
