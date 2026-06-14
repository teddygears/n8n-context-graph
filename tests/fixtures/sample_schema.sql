CREATE TABLE IF NOT EXISTS "automation"."phase1_lifecycle" (
  id SERIAL PRIMARY KEY,
  student_id INTEGER NOT NULL,
  user_id INTEGER NOT NULL,
  trial_lesson_id INTEGER,
  trial_scheduled_at TIMESTAMP,
  trial_booked_at TIMESTAMP,
  matched_mentor_id INTEGER,
  matched_mentor_name VARCHAR(255),
  mentor_rank_pairs JSONB,
  suggested_slots JSONB,
  booking_requested_at TIMESTAMP,
  booking_requested_slot TIMESTAMP,
  conversion_offer_tier VARCHAR(50),
  tier_request VARCHAR(50),
  funnel_stage VARCHAR(100),
  match_source VARCHAR(100),
  recipient VARCHAR(255),
  channel VARCHAR(50),
  provider VARCHAR(50),
  status VARCHAR(50),
  message_preview TEXT,
  provider_response TEXT,
  event_name VARCHAR(255),
  payload JSONB,
  processed BOOLEAN DEFAULT FALSE,
  created_at TIMESTAMP DEFAULT NOW(),
  updated_at TIMESTAMP DEFAULT NOW(),
  "validFrom" TIMESTAMP,
  "validTo" TIMESTAMP
);

CREATE TABLE IF NOT EXISTS "public"."EventOutbox" (
  id SERIAL PRIMARY KEY,
  event_name VARCHAR(255) NOT NULL,
  payload JSONB,
  processed BOOLEAN DEFAULT FALSE,
  created_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS "public"."Mentors" (
  id SERIAL PRIMARY KEY,
  name VARCHAR(255),
  phone VARCHAR(50),
  email VARCHAR(255)
);

SELECT * FROM automation.phase1_lifecycle WHERE student_id = 123;
SELECT event_name, payload FROM "public"."EventOutbox" WHERE processed = FALSE;
UPDATE automation.phase1_lifecycle SET status = 'sent', message_preview = 'Message text' WHERE id = 1;
INSERT INTO test_table (student_id, user_id, channel) VALUES (1, 2, 'slack');
