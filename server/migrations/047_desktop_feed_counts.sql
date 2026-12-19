-- How often Smara for Windows asks this server for updates or downloads an installer, counted per day and app version.
-- Only counts: no address, no device id, no account. It shows Desktop use by people who never signed in to a Smara account.
CREATE TABLE IF NOT EXISTS desktop_feed_counts (
    day     date    NOT NULL,
    kind    text    NOT NULL,
    version text    NOT NULL,
    n       integer NOT NULL DEFAULT 0,
    PRIMARY KEY (day, kind, version)
);
