-- Membership is provisioned by the database owner. The web role can only read it.
CREATE TABLE demo_accounts (
    profile_id text PRIMARY KEY REFERENCES profiles(id) ON DELETE CASCADE
);
