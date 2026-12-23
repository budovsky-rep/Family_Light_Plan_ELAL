PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- 0a. Users: Verified Gmail / Google OIDC accounts & opt-in future notification readiness
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,                          -- UUID v4 internal user_id
    google_sub TEXT NOT NULL UNIQUE,              -- Immutable Google OIDC 'sub' claim
    email TEXT NOT NULL UNIQUE,                   -- Normalized lowercase verified Gmail/Google address
    email_verified INTEGER NOT NULL DEFAULT 1 CHECK (email_verified IN (0, 1)),
    display_name TEXT NOT NULL DEFAULT '',
    notification_email TEXT NOT NULL,             -- Locked to verified email for future notifications
    notifications_enabled INTEGER NOT NULL DEFAULT 0 CHECK (notifications_enabled IN (0, 1)),
    notification_preferences_json TEXT NOT NULL DEFAULT '{"award_seat_alerts":false,"holiday_reminders":false,"preferred_locale":"he"}',
    notification_consent_updated_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_login_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_users_email ON users(email);

-- 0b. AuthSessions: Revocable server-side sessions storing SHA-256 token digest only
CREATE TABLE IF NOT EXISTS auth_sessions (
    id TEXT PRIMARY KEY,                          -- UUID v4
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    token_sha256 TEXT NOT NULL UNIQUE,            -- SHA-256 hex digest of raw cookie token (raw token never stored)
    csrf_token TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    last_seen_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL,
    revoked_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_user_id ON auth_sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires ON auth_sessions(expires_at);

-- 0c. OAuthLoginStates: Single-use 10-minute PKCE (S256) + Login-CSRF cookie binding
CREATE TABLE IF NOT EXISTS oauth_login_states (
    state_sha256 TEXT PRIMARY KEY,
    code_verifier TEXT NOT NULL,
    nonce TEXT NOT NULL,
    browser_binding_sha256 TEXT NOT NULL,
    return_to TEXT NOT NULL DEFAULT '/',
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL
);

-- 1. FamilyProfile: Stores household configuration and default household Matmid summary
CREATE TABLE IF NOT EXISTS family_profiles (
    id TEXT PRIMARY KEY,                          -- UUID v4 or user-profile-<user_id>
    user_id TEXT REFERENCES users(id) ON DELETE CASCADE,
    is_legacy_quarantined INTEGER NOT NULL DEFAULT 0 CHECK (is_legacy_quarantined IN (0, 1)),
    profile_name TEXT NOT NULL DEFAULT 'המשפחה שלי',
    adults_count INTEGER NOT NULL DEFAULT 2 CHECK (adults_count BETWEEN 1 AND 6),
    matmid_points_balance INTEGER NOT NULL DEFAULT 0 CHECK (matmid_points_balance >= 0),
    has_flycard INTEGER NOT NULL DEFAULT 1 CHECK (has_flycard IN (0, 1)),
    flycard_tier TEXT NOT NULL DEFAULT 'FLY_CARD_PREMIUM' CHECK (flycard_tier IN ('NONE', 'FLY_CARD', 'FLY_CARD_PREMIUM')),
    flycard_companion_vouchers INTEGER NOT NULL DEFAULT 0 CHECK (flycard_companion_vouchers >= 0),
    point_valuation_usd REAL NOT NULL DEFAULT 0.016 CHECK (point_valuation_usd > 0.0),
    preferred_currency TEXT NOT NULL DEFAULT 'USD' CHECK (preferred_currency IN ('USD', 'ILS', 'EUR')),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_family_profiles_user_id ON family_profiles(user_id) WHERE user_id IS NOT NULL;

-- 2. PassengerLoyaltyWallet: Per-passenger available points across multiple frequent flyer clubs & credit card programs
CREATE TABLE IF NOT EXISTS passenger_loyalty_wallets (
    id TEXT PRIMARY KEY,                          -- UUID v4
    family_profile_id TEXT NOT NULL REFERENCES family_profiles(id) ON DELETE CASCADE,
    passenger_id TEXT NOT NULL,                   -- e.g. 'ADULT_1', 'ADULT_2', 'CHILD_1', or 'FAMILY_POOL'
    passenger_name TEXT NOT NULL,                 -- e.g. 'הורה 1', 'הורה 2', 'ילד/ה 1'
    program_code TEXT NOT NULL CHECK (program_code IN (
        'ELAL_MATMID',                            -- מועדון הנוסע המתמיד אל על
        'BRITISH_AVIOS',                          -- British Airways / Qatar / Finnair Avios (oneworld)
        'FLYING_BLUE',                            -- Air France / KLM Flying Blue (SkyTeam + Family Pool)
        'UNITED_MILEAGEPLUS',                     -- United MileagePlus (Star Alliance + Miles Pooling)
        'MILES_AND_MORE',                         -- Lufthansa / Swiss / Austrian Miles & More (Mileage Pooling)
        'DELTA_SKYMILES',                         -- Delta SkyMiles (SkyTeam + El Al partner awards)
        'QANTAS_FREQUENT_FLYER',                  -- Qantas Frequent Flyer (El Al & oneworld partner awards)
        'AEGEAN_MILES_BONUS',                     -- Aegean Miles+Bonus (Star Alliance + Together account)
        'AMEX_MR_ISRAEL',                         -- אמריקן אקספרס ישראל (נקודות ניתנות להמרה למועדוני תעופה)
        'ISRAELI_CC_TRAVEL_POINTS'                -- נקודות כרטיסי אשראי (MAX Sky / Cal Fly / Isracard)
    )),
    available_points INTEGER NOT NULL DEFAULT 0 CHECK (available_points >= 0),
    can_pool_with_family INTEGER NOT NULL DEFAULT 0 CHECK (can_pool_with_family IN (0, 1)),
    pool_group_id TEXT,                           -- Optional shared pool ID when club supports family pooling
    transfer_ratio_to_airline REAL NOT NULL DEFAULT 1.0 CHECK (transfer_ratio_to_airline > 0.0),
    has_club_credit_card INTEGER NOT NULL DEFAULT 0 CHECK (has_club_credit_card IN (0, 1)), -- e.g. FlyCard per passenger
    companion_vouchers_count INTEGER NOT NULL DEFAULT 0 CHECK (companion_vouchers_count >= 0),
    point_valuation_cents REAL NOT NULL DEFAULT 1.5 CHECK (point_valuation_cents > 0.0),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_loyalty_wallets_profile_pax ON passenger_loyalty_wallets(family_profile_id, passenger_id, program_code);

-- 3. ChildFramework: Stores each child's age and (optionally, when searching by vacations) their Israeli Ministry of Education framework
CREATE TABLE IF NOT EXISTS child_frameworks (
    id TEXT PRIMARY KEY,                          -- UUID v4
    family_profile_id TEXT NOT NULL REFERENCES family_profiles(id) ON DELETE CASCADE,
    child_name TEXT NOT NULL DEFAULT 'ילד/ה',
    child_age_years INTEGER NOT NULL CHECK (child_age_years BETWEEN 0 AND 21), -- Age in years (0-21) for airline fare & vacation matching
    birth_date TEXT,                              -- Optional ISO-8601 YYYY-MM-DD
    passenger_Current_type TEXT NOT NULL DEFAULT 'CHILD' CHECK (passenger_Current_type IN (
        'INFANT_LAP',                             -- Under 2 on parent lap
        'INFANT_SEAT',                            -- Under 2 in dedicated seat
        'CHILD',                                  -- Ages 2-11
        'YOUTH'                                   -- Ages 12-17
    )),
    -- Optional educational framework (nullable: only required when user wants to match vacations by child framework):
    framework_type TEXT CHECK (framework_type IS NULL OR framework_type IN (
        'DAYCARE_SUPERVISED',                     -- מעונות יום ומשפחתונים בפיקוח (גילאי 0-3, סיום 8 באוגוסט)
        'MUNICIPAL_GAN',                          -- גני ילדים רשמיים (גילאי 3-6, סיום 30 ביוני + ניצנים)
        'ELEMENTARY_1_3',                         -- בית ספר יסודי כיתות א'-ג' (סיום 30 ביוני + ניצנים)
        'ELEMENTARY_4_6',                         -- בית ספר יסודי כיתות ד'-ו' (סיום 30 ביוני)
        'MIDDLE_SCHOOL_7_9',                      -- חטיבת ביניים כיתות ז'-ט' (חופשות יסודי בשנה + סיום 20 ביוני)
        'HIGH_SCHOOL_10_12',                      -- חטיבה עליונה כיתות י'-י"ב (סיום 20 ביוני + אסרו חג סוכות + בגרויות)
        'SPECIAL_ED',                             -- חינוך מיוחד (מסגרת מוארכת עד 15 באוגוסט)
        'RELIGIOUS_HAREDI'                        -- ממלכתי-דתי / מוסדות חרדיים (צומות ובין הזמנים)
    )),
    education_stream TEXT NOT NULL DEFAULT 'MAMLACHTI' CHECK (education_stream IN (
        'MAMLACHTI', 'MAMLACHTI_DATI', 'CHAREDI', 'SPECIAL_EDUCATION'
    )),
    school_week_days INTEGER NOT NULL DEFAULT 5 CHECK (school_week_days IN (5, 6)),
    holiday_extension_mode TEXT NOT NULL DEFAULT 'NONE' CHECK (holiday_extension_mode IN (
        'NONE',                                   -- ללא צהרון/ניצנים
        'NITZANIM_CHAGIM_ONLY',                   -- בית הספר של החגים בלבד (5 ימים בחנוכה + 5 ימים לפני פסח)
        'NITZANIM_FULL_WITH_JULY'                 -- ניצנים מלא כולל בית הספר של החופש הגדול (כל חודש יולי)
    )),
    treat_camp_as_vacation INTEGER NOT NULL DEFAULT 1 CHECK (treat_camp_as_vacation IN (0, 1)),
    max_school_days_missed INTEGER NOT NULL DEFAULT 2 CHECK (max_school_days_missed BETWEEN 0 AND 14),
    absence_penalty_weight REAL NOT NULL DEFAULT 1.0 CHECK (absence_penalty_weight >= 0.0),
    bagrut_blackout_dates_json TEXT NOT NULL DEFAULT '[]' -- JSON array of YYYY-MM-DD exam dates
);

-- 4. MoEVacationWindow: Official Israeli Ministry of Education holiday & vacation windows per school year
CREATE TABLE IF NOT EXISTS moe_vacation_windows (
    id TEXT PRIMARY KEY,                          -- e.g. '2026_2027_PESACH_ELEMENTARY_1_3'
    school_year TEXT NOT NULL,                    -- e.g. '2025-2026' (תשפ"ו), '2026-2027' (תשפ"ז)
    circular_id TEXT NOT NULL,                    -- e.g. 'schedule-o', '0346', '0363', '0364'
    holiday_code TEXT NOT NULL,                   -- e.g. 'ROSH_HASHANAH', 'YOM_KIPPUR_SUKKOT', 'HANUKKAH', 'PURIM', 'PESACH', 'YOM_HAATZMAUT', 'LAG_BAOMER', 'SHAVUOT', 'SUMMER_JUNE_20_30', 'SUMMER_JULY', 'SUMMER_AUGUST'
    holiday_name_he TEXT NOT NULL,
    holiday_name_en TEXT NOT NULL,
    framework_type TEXT NOT NULL CHECK (framework_type IN (
        'DAYCARE_SUPERVISED', 'MUNICIPAL_GAN', 'ELEMENTARY_1_3', 'ELEMENTARY_4_6',
        'MIDDLE_SCHOOL_7_9', 'HIGH_SCHOOL_10_12', 'SPECIAL_ED', 'RELIGIOUS_HAREDI'
    )),
    start_date TEXT NOT NULL,                     -- ISO-8601 YYYY-MM-DD (first day off school)
    end_date TEXT NOT NULL,                       -- ISO-8601 YYYY-MM-DD (last day off school)
    resumes_on_date TEXT NOT NULL,                -- ISO-8601 YYYY-MM-DD (day studies resume)
    is_covered_by_nitzanim INTEGER NOT NULL DEFAULT 0 CHECK (is_covered_by_nitzanim IN (0, 1)),
    nitzanim_start_date TEXT,                     -- ISO-8601 YYYY-MM-DD if Nitzanim operates during part of window
    nitzanim_end_date TEXT,                       -- ISO-8601 YYYY-MM-DD
    tlv_airport_closed INTEGER NOT NULL DEFAULT 0 CHECK (tlv_airport_closed IN (0, 1)),
    calendar_sync_source TEXT NOT NULL DEFAULT 'OFFICIAL_MOE_CIRCULAR' CHECK (calendar_sync_source IN (
        'OFFICIAL_MOE_CIRCULAR',                  -- Pre-seeded or verified MoE Director General Circular
        'AUTO_SYNCED_CIRCULAR',                   -- Automatically fetched by yearly MoECalendarAutoUpdaterService
        'HEBREW_RULE_PROJECTED',                  -- Algorithmically projected via pyluach/Hebcal + MoE statutory rules
        'USER_MUNICIPAL_OVERRIDE'                 -- Local municipal/school override by user
    )),
    last_synced_at TEXT NOT NULL DEFAULT (datetime('now')),
    source_reference TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_moe_vacation_year_framework ON moe_vacation_windows(school_year, framework_type, start_date);

-- 5. FlightSearchQuery: Captures user search execution across Date Mode (Specific Dates or Holiday Direct Intent) and Airline Mode (1/2)
CREATE TABLE IF NOT EXISTS flight_search_queries (
    id TEXT PRIMARY KEY,                          -- UUID v4
    family_profile_id TEXT REFERENCES family_profiles(id) ON DELETE CASCADE,
    date_selection_mode TEXT NOT NULL CHECK (date_selection_mode IN (
        'SPECIFIC_DATES',                         -- Mode 1: Specific / Flexible Dates
        'HOLIDAY_DIRECT_INTENT'                   -- Holiday Mode: Specific Holiday/Vacation + Year Planner (e.g. Pesach 2027)
    )),
    airline_selection_mode TEXT NOT NULL CHECK (airline_selection_mode IN (
        'EL_AL_ONLY',                             -- R3 Mode 1: Focus on El Al (including rbddataclients bonus)
        'ALL_AIRLINES'                            -- R3 Mode 2: All Airlines (including multi-club bonus & commercial fares)
    )),
    search_elal_bonus_tickets INTEGER NOT NULL DEFAULT 1 CHECK (search_elal_bonus_tickets IN (0, 1)),
    include_sundor_flights INTEGER NOT NULL DEFAULT 1 CHECK (include_sundor_flights IN (0, 1)),
    origin_iata TEXT NOT NULL DEFAULT 'TLV',
    destination_iatas_json TEXT NOT NULL,         -- JSON array of IATA/Metro codes or '["ANYWHERE"]'
    -- Specific Dates fields:
    specific_departure_date TEXT,                 -- YYYY-MM-DD
    specific_return_date TEXT,                    -- YYYY-MM-DD
    flex_days_plus_minus INTEGER NOT NULL DEFAULT 0 CHECK (flex_days_plus_minus BETWEEN 0 AND 7),
    -- School-year & holiday filter fields:
    school_year TEXT,                             -- e.g. '2025-2026', '2026-2027', '2027-2028'
    target_holiday_codes_json TEXT,               -- JSON array of holiday_code strings
    -- Direct Holiday/Vacation + Year fields:
    direct_holiday_code TEXT,                     -- Selected holiday/vacation code: e.g. 'PESACH', 'SUKKOT', 'HANUKKAH', 'ROSH_HASHANAH', 'PURIM', 'SHAVUOT', 'SUMMER_JULY', 'SUMMER_AUGUST'
    direct_target_year INTEGER CHECK (direct_target_year IS NULL OR direct_target_year BETWEEN 2025 AND 2035), -- Selected year: e.g. 2027
    min_trip_nights INTEGER NOT NULL DEFAULT 4 CHECK (min_trip_nights >= 1),
    max_trip_nights INTEGER NOT NULL DEFAULT 10 CHECK (max_trip_nights >= min_trip_nights),
    max_bridge_days_shift INTEGER NOT NULL DEFAULT 3 CHECK (max_bridge_days_shift BETWEEN 0 AND 5),
    overlap_policy TEXT NOT NULL DEFAULT 'CAMP_ADJUSTED_INTERSECTION' CHECK (overlap_policy IN (
        'STRICT_ALL_CHILDREN_OFF',
        'CAMP_ADJUSTED_INTERSECTION'
    )),
    -- El Al & Multi-Club Bonus Filters:
    preferred_cabins_json TEXT NOT NULL DEFAULT '["ECONOMY","PREMIUM","BUSINESS"]',
    enabled_loyalty_programs_json TEXT NOT NULL DEFAULT '["ELAL_MATMID"]', -- Can include multiple clubs per passenger
    preferred_vacation_types_json TEXT NOT NULL DEFAULT '[]',
    weather_filter_mode TEXT NOT NULL DEFAULT 'SOFT_PRIORITIZE' CHECK (weather_filter_mode IN ('SOFT_PRIORITIZE', 'HARD_THRESHOLD')),
    min_weather_suitability_score REAL CHECK (min_weather_suitability_score IS NULL OR (min_weather_suitability_score BETWEEN 0.0 AND 100.0)),
    allow_hybrid_bonus_cash INTEGER NOT NULL DEFAULT 1 CHECK (allow_hybrid_bonus_cash IN (0, 1)),
    direct_flights_only INTEGER NOT NULL DEFAULT 1 CHECK (direct_flights_only IN (0, 1)),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 6. ElAlBonusAvailability: Cached Classic Award records fetched from https://www.elal.com/rbddataclients/
CREATE TABLE IF NOT EXISTS elal_bonus_availability (
    id TEXT PRIMARY KEY,                          -- Deterministic key: flight_number + '_' + flight_date
    origin_iata TEXT NOT NULL,                    -- Exact 3-letter airport IATA (e.g. 'TLV', 'JFK', 'EWR', 'LHR', 'LTN')
    destination_iata TEXT NOT NULL,               -- Exact 3-letter airport IATA
    direction TEXT NOT NULL CHECK (direction IN ('OUTBOUND', 'INBOUND')),
    flight_number TEXT NOT NULL,                  -- e.g. 'LY381', 'LY001', 'LY5121' (Sun d'Or)
    operating_carrier TEXT NOT NULL DEFAULT 'LY', -- 'LY' (El Al mainline) or '2U' (Sun d'Or)
    flight_date TEXT NOT NULL,                    -- YYYY-MM-DD
    departure_time_local TEXT NOT NULL,           -- HH:MM
    arrival_time_local TEXT NOT NULL,             -- HH:MM
    aircraft_type TEXT,                           -- e.g. '789', '788', '772', '739', '738'
    -- Seat counts reported by https://www.elal.com/rbddataclients/ (0, 1, or 2 representing '2+ seats'):
    economy_award_seats INTEGER NOT NULL DEFAULT 0 CHECK (economy_award_seats BETWEEN 0 AND 9),
    economy_seats_is_two_plus INTEGER NOT NULL DEFAULT 0 CHECK (economy_seats_is_two_plus IN (0, 1)),
    economy_rbd_code TEXT NOT NULL DEFAULT 'E',   -- Classic Award Economy RBD ('E' / 'X' / 'U')
    premium_award_seats INTEGER NOT NULL DEFAULT 0 CHECK (premium_award_seats BETWEEN 0 AND 9),
    premium_seats_is_two_plus INTEGER NOT NULL DEFAULT 0 CHECK (premium_seats_is_two_plus IN (0, 1)),
    premium_rbd_code TEXT NOT NULL DEFAULT 'P',   -- Classic Award Premium RBD ('P' / 'A' / 'R')
    business_award_seats INTEGER NOT NULL DEFAULT 0 CHECK (business_award_seats BETWEEN 0 AND 9),
    business_seats_is_two_plus INTEGER NOT NULL DEFAULT 0 CHECK (business_seats_is_two_plus IN (0, 1)),
    business_rbd_code TEXT NOT NULL DEFAULT 'I',  -- Classic Award Business RBD ('I' / 'W')
    -- Points & mandatory airport taxes per passenger (one-way):
    award_zone TEXT NOT NULL DEFAULT 'ZONE_B',    -- 'ZONE_A' .. 'ZONE_E'
    economy_points_per_pax INTEGER,
    premium_points_per_pax INTEGER,
    business_points_per_pax INTEGER,
    flycard_promo_active INTEGER NOT NULL DEFAULT 0 CHECK (flycard_promo_active IN (0, 1)),
    taxes_usd_per_pax REAL NOT NULL DEFAULT 0.0 CHECK (taxes_usd_per_pax >= 0.0),
    source_url TEXT NOT NULL DEFAULT 'https://www.elal.com/rbddataclients/',
    fetched_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL                      -- TTL expiration timestamp
);
CREATE INDEX IF NOT EXISTS idx_elal_bonus_route_date ON elal_bonus_availability(origin_iata, destination_iata, flight_date);

-- 7. FlightItinerary: Round-trip or Open-Jaw flight pairing (El Al Bonus, Hybrid, or All-Airlines Cash)
CREATE TABLE IF NOT EXISTS flight_itineraries (
    id TEXT PRIMARY KEY,                          -- UUID v4
    search_query_id TEXT NOT NULL REFERENCES flight_search_queries(id) ON DELETE CASCADE,
    origin_iata TEXT NOT NULL,
    destination_iata TEXT NOT NULL,
    return_origin_iata TEXT NOT NULL,             -- Matches destination_iata or alternate airport for Open-Jaw
    destination_city_he TEXT NOT NULL,
    destination_city_en TEXT NOT NULL,
    departure_date TEXT,                          -- YYYY-MM-DD (NULL for INBOUND_ONLY one-way)
    return_date TEXT,                             -- YYYY-MM-DD (NULL for OUTBOUND_ONLY one-way)
    trip_nights INTEGER CHECK (trip_nights IS NULL OR trip_nights >= 1),
    primary_carrier_iata TEXT NOT NULL,           -- 'LY' or other carrier ('A3', 'LH', 'BA', 'W6', 'FR', 'IZ', '6H')
    is_elal_flight INTEGER NOT NULL CHECK (is_elal_flight IN (0, 1)),
    utilizes_elal_bonus INTEGER NOT NULL CHECK (utilizes_elal_bonus IN (0, 1)),
    fulfillment_strategy TEXT NOT NULL CHECK (fulfillment_strategy IN (
        'FULL_BONUS_SAME_CABIN',                  -- Strategy 1: All passengers in same award cabin (requires checkout verify if >2)
        'SPLIT_CABIN_BONUS',                      -- Strategy 2: 100% Bonus split across cabins on same flight (e.g. 2 Econ + 2 Prem/Biz)
        'HYBRID_BONUS_PLUS_CASH',                 -- Strategy 3: Bonus tickets + Commercial Cash tickets on exact same flight
        'ONE_WAY_BONUS_ONE_WAY_CASH',             -- Strategy 4: Asymmetric direction mix or Open-Jaw Bonus
        'CASH_AND_POINTS',                        -- Strategy 5: El Al commercial fare discounted with Matmid Cash & Points
        'MULTI_CLUB_PER_PASSENGER_SPLIT',         -- Strategy 6: Multi-passenger / multi-club point split across wallets
        'COMMERCIAL_CASH_ONLY'                    -- Pure cash itinerary (All Airlines or El Al cash benchmark)
    )),
    outbound_legs_json TEXT NOT NULL,             -- JSON array of FlightLeg objects
    inbound_legs_json TEXT NOT NULL,              -- JSON array of FlightLeg objects
    outbound_bonus_id TEXT REFERENCES elal_bonus_availability(id),
    inbound_bonus_id TEXT REFERENCES elal_bonus_availability(id),
    seated_passengers_count INTEGER NOT NULL DEFAULT 1 CHECK (seated_passengers_count >= 1),
    bonus_tickets_count INTEGER NOT NULL DEFAULT 0 CHECK (bonus_tickets_count >= 0),
    cash_tickets_count INTEGER NOT NULL DEFAULT 0 CHECK (cash_tickets_count >= 0),
    primary_cabin TEXT NOT NULL DEFAULT 'ECONOMY' CHECK (primary_cabin IN ('ECONOMY', 'PREMIUM', 'BUSINESS')),
    points_used_by_wallet_json TEXT NOT NULL DEFAULT '{}', -- JSON map of wallet_id/program_code -> points deducted per passenger
    requires_two_plus_seat_verification INTEGER NOT NULL DEFAULT 0 CHECK (requires_two_plus_seat_verification IN (0, 1)),
    total_matmid_points INTEGER NOT NULL DEFAULT 0 CHECK (total_matmid_points >= 0),
    total_taxes_and_fees_usd REAL NOT NULL DEFAULT 0.0 CHECK (total_taxes_and_fees_usd >= 0.0),
    total_supplemental_cash_fares_usd REAL NOT NULL DEFAULT 0.0 CHECK (total_supplemental_cash_fares_usd >= 0.0),
    total_baggage_fees_usd REAL NOT NULL DEFAULT 0.0 CHECK (total_baggage_fees_usd >= 0.0),
    total_out_of_pocket_cash_usd REAL NOT NULL CHECK (total_out_of_pocket_cash_usd >= 0.0),
    full_cash_benchmark_usd REAL NOT NULL CHECK (full_cash_benchmark_usd >= 0.0),
    net_cash_saved_usd REAL NOT NULL DEFAULT 0.0,
    cents_per_point_value REAL,                   -- (full_cash_benchmark_usd - total_out_of_pocket_cash_usd) * 100.0 / total_matmid_points
    rbddataclients_verify_url TEXT,               -- Direct link to https://www.elal.com/rbddataclients/
    booking_deep_link_url TEXT NOT NULL
);

-- 8. VacationOptionProposal: Joins a FlightItinerary with MoE Multi-Child School Break Alignment Metrics
CREATE TABLE IF NOT EXISTS vacation_option_proposals (
    id TEXT PRIMARY KEY,                          -- UUID v4
    search_query_id TEXT NOT NULL REFERENCES flight_search_queries(id) ON DELETE CASCADE,
    itinerary_id TEXT NOT NULL REFERENCES flight_itineraries(id) ON DELETE CASCADE,
    associated_holiday_codes_json TEXT NOT NULL,  -- JSON array e.g. '["PESACH"]'
    window_set_type TEXT NOT NULL DEFAULT 'CAMP_ADJUSTED_INTERSECTION' CHECK (window_set_type IN (
        'STRICT_INTERSECTION',                    -- Set I: All children strictly off (no school, no camp)
        'CAMP_ADJUSTED_INTERSECTION',             -- Set I_camp: All children off school (includes Nitzanim days)
        'FRAMEWORK_DELTA_UNION',                  -- Set U: Partial framework overlap (e.g. June 20-30 Middle/High off)
        'SPECIFIC_USER_WINDOW'                    -- Mode 1 user-selected dates
    )),
    school_absence_penalty REAL NOT NULL,         -- SAP weighted school absence penalty across children
    childcare_coverage_gain REAL NOT NULL,        -- CCG fraction of trip covering unsupervised vacation/weekend days
    per_child_impact_json TEXT NOT NULL,          -- JSON array of ChildTripImpact objects
    total_school_days_missed_across_children INTEGER NOT NULL CHECK (total_school_days_missed_across_children >= 0),
    max_single_child_school_days_missed INTEGER NOT NULL CHECK (max_single_child_school_days_missed >= 0),
    -- Explicit Mathematical Scoring Breakdown (0 to 100):
    holiday_alignment_score REAL NOT NULL DEFAULT 0.0 CHECK (holiday_alignment_score >= 0.0 AND holiday_alignment_score <= 100.0), -- HAS
    flight_bonus_value_score REAL NOT NULL CHECK (flight_bonus_value_score BETWEEN 0.0 AND 100.0),   -- FBVS
    weather_suitability_score REAL NOT NULL DEFAULT 0.0 CHECK (weather_suitability_score BETWEEN 0.0 AND 100.0), -- WSS
    vacation_type_scores_json TEXT NOT NULL DEFAULT '{}',
    weather_metrics_json TEXT,
    alternative_strategies_json TEXT NOT NULL DEFAULT '[]',
    ctos_breakdown_json TEXT,
    combined_trip_optimization_score REAL NOT NULL CHECK (combined_trip_optimization_score BETWEEN 0.0 AND 100.0), -- CTOS
    explanation_summary_he TEXT NOT NULL,         -- Hebrew explanation of school break alignment + bonus value
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_proposals_query_rank ON vacation_option_proposals(search_query_id, combined_trip_optimization_score DESC);

-- [DDL] M6 Schema Extension (Tables 12–16 overall; compatible with PRAGMA foreign_keys = ON and SQLite 3.53+)

-- 9. DailyVisitorSalt: Rotating 32-byte CSPRNG daily HMAC keys (auto-purged after 48h; zero raw IP storage)
CREATE TABLE IF NOT EXISTS daily_visitor_salts (
    salt_date TEXT PRIMARY KEY,                    -- UTC date YYYY-MM-DD
    salt_hex TEXT NOT NULL CHECK (length(salt_hex) = 64), -- 32-byte CSPRNG key hex-encoded
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 10. UsageEvent: First-party privacy-preserving server & beacon telemetry ledger
CREATE TABLE IF NOT EXISTS usage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL CHECK (event_type IN (
        'page_visit',
        'search_executed',
        'open_proposal',
        'gmail_signin',
        'outbound_booking_click',
        'proposal_saved',
        'proposal_shared',
        'proposal_emailed',
        'alert_created',
        'alert_triggered',
        'alert_opened'
    )),
    event_date TEXT NOT NULL,                      -- UTC YYYY-MM-DD for fast daily partitioning
    visitor_day_hash TEXT NOT NULL CHECK (length(visitor_day_hash) = 32), -- HMAC-SHA256(daily_salt, ip|ua_family|lang)[:32]
    funnel_session_key TEXT,                       -- Optional daily session correlation hash (same-day only, never persisted in cookies)
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL, -- Scrubbed to NULL on account deletion while keeping anonymous totals
    is_authenticated INTEGER NOT NULL DEFAULT 0 CHECK (is_authenticated IN (0, 1)),
    calendar_mode TEXT CHECK (calendar_mode IS NULL OR calendar_mode IN ('MOE', 'WORKPLACE')),
    date_selection_mode TEXT CHECK (date_selection_mode IS NULL OR date_selection_mode IN ('SPECIFIC_DATES', 'HOLIDAY_DIRECT_INTENT')),
    airline_selection_mode TEXT CHECK (airline_selection_mode IS NULL OR airline_selection_mode IN ('EL_AL_ONLY', 'ALL_AIRLINES')),
    holiday_code TEXT,                             -- e.g. 'PESACH', 'SUKKOT', 'BEST_YEAR_MAXIMIZER'
    target_year INTEGER CHECK (target_year IS NULL OR target_year BETWEEN 2025 AND 2035),
    travel_month TEXT,                             -- YYYY-MM derived from departure date or holiday anchor
    destination_iata TEXT,                         -- Primary destination IATA/Metro or 'ANYWHERE'
    destinations_json TEXT,                        -- JSON array of requested destination codes for json_each() breakdown
    seated_passengers_count INTEGER CHECK (seated_passengers_count IS NULL OR seated_passengers_count BETWEEN 1 AND 12),
    results_count INTEGER CHECK (results_count IS NULL OR results_count >= 0),
    bonus_results_count INTEGER CHECK (bonus_results_count IS NULL OR bonus_results_count >= 0),
    is_zero_result INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_result IN (0, 1)),
    is_zero_bonus_seats INTEGER NOT NULL DEFAULT 0 CHECK (is_zero_bonus_seats IN (0, 1)),
    proposal_id TEXT,                              -- Soft reference (never FK; works for ephemeral guest proposals)
    outbound_target TEXT CHECK (outbound_target IS NULL OR outbound_target IN (
        'ELAL_BOOKING',
        'ELAL_RBD_VERIFY',
        'GOOGLE_FLIGHTS'
    )),
    locale TEXT NOT NULL DEFAULT 'he' CHECK (locale IN ('he', 'en')),
    viewport_bucket TEXT CHECK (viewport_bucket IS NULL OR viewport_bucket IN ('mobile', 'tablet', 'desktop')),
    referrer_host TEXT,
    ua_family TEXT CHECK (ua_family IS NULL OR ua_family IN (
        'chrome', 'safari', 'firefox', 'edge', 'mobile_app', 'other'
    )),
    metadata_json TEXT NOT NULL DEFAULT '{}',      -- Non-PII structured attributes (<= 1 KB)
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_usage_events_type_date ON usage_events(event_type, event_date);
CREATE INDEX IF NOT EXISTS idx_usage_events_visitor_date ON usage_events(visitor_day_hash, event_date, event_type, created_at);
CREATE INDEX IF NOT EXISTS idx_usage_events_search_dims ON usage_events(event_date, airline_selection_mode, holiday_code, destination_iata)
    WHERE event_type = 'search_executed';
CREATE INDEX IF NOT EXISTS idx_usage_events_zero_results ON usage_events(event_date, destination_iata, holiday_code, travel_month)
    WHERE event_type = 'search_executed' AND (is_zero_result = 1 OR is_zero_bonus_seats = 1);
CREATE INDEX IF NOT EXISTS idx_usage_events_travel_month ON usage_events(travel_month, destination_iata, holiday_code)
    WHERE event_type = 'search_executed' AND travel_month IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_usage_events_user_id ON usage_events(user_id)
    WHERE user_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_usage_events_outbound_date ON usage_events(event_date, outbound_target)
    WHERE event_type = 'outbound_booking_click';

-- 11. SavedProposal: Snapshot-first user shortlist (no cascading FK to vacation_option_proposals)
CREATE TABLE IF NOT EXISTS saved_proposals (
    id TEXT PRIMARY KEY,                           -- UUID v4
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    proposal_fingerprint TEXT NOT NULL,            -- Deterministic SHA-256(dest|dep_date|ret_date|out_flt|in_flt|cabin|strategy)
    source_proposal_id TEXT,                       -- Optional soft reference to originating proposal_id
    origin_iata TEXT NOT NULL DEFAULT 'TLV',
    destination_iata TEXT NOT NULL,
    destination_city_he TEXT NOT NULL,
    destination_city_en TEXT NOT NULL,
    departure_date TEXT,                           -- YYYY-MM-DD (NULL for INBOUND_ONLY one-way)
    return_date TEXT,                              -- YYYY-MM-DD (NULL for OUTBOUND_ONLY one-way)
    trip_nights INTEGER CHECK (trip_nights IS NULL OR trip_nights >= 1),
    holiday_code TEXT,                             -- Primary holiday code if applicable
    outbound_flight_number TEXT,                   -- e.g. 'LY385'
    inbound_flight_number TEXT,                    -- e.g. 'LY386'
    primary_cabin TEXT NOT NULL DEFAULT 'ECONOMY' CHECK (primary_cabin IN ('ECONOMY', 'PREMIUM', 'BUSINESS')),
    bonus_direction_coverage TEXT NOT NULL DEFAULT 'BOTH_DIRECTIONS' CHECK (bonus_direction_coverage IN (
        'BOTH_DIRECTIONS', 'OUTBOUND_ONLY', 'INBOUND_ONLY', 'NONE'
    )),
    seated_passengers_count INTEGER NOT NULL DEFAULT 2 CHECK (seated_passengers_count BETWEEN 1 AND 12),
    min_points_per_ticket INTEGER NOT NULL DEFAULT 0 CHECK (min_points_per_ticket >= 0),
    total_matmid_points INTEGER NOT NULL DEFAULT 0 CHECK (total_matmid_points >= 0),
    workdays_off_required REAL,                    -- Saved workday cost for comparison matrix
    combined_trip_optimization_score REAL NOT NULL DEFAULT 0.0 CHECK (combined_trip_optimization_score BETWEEN 0.0 AND 100.0),
    user_note TEXT NOT NULL DEFAULT '' CHECK (length(user_note) <= 300), -- Short luggage-tag comparison note
    proposal_snapshot_json TEXT NOT NULL,          -- Full immutable serialized proposal & itinerary JSON
    live_availability_status TEXT NOT NULL DEFAULT 'UNKNOWN' CHECK (live_availability_status IN (
        'AVAILABLE', 'PARTIAL_AVAILABLE', 'LOW_SEATS', 'SOLD_OUT', 'DATE_PASSED', 'UNAVAILABLE', 'UNKNOWN'
    )),
    live_outbound_seats INTEGER CHECK (live_outbound_seats IS NULL OR live_outbound_seats BETWEEN 0 AND 9),
    live_inbound_seats INTEGER CHECK (live_inbound_seats IS NULL OR live_inbound_seats BETWEEN 0 AND 9),
    last_rechecked_at TEXT,
    is_archived INTEGER NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1)),
    return_origin_iata TEXT NOT NULL DEFAULT '',
    outbound_bonus_id TEXT,
    inbound_bonus_id TEXT,
    saved_min_points_per_bonus_ticket INTEGER,
    saved_outbound_seats INTEGER,
    saved_inbound_seats INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(user_id, proposal_fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_saved_proposals_user_active ON saved_proposals(user_id, is_archived, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_saved_proposals_dest_dates ON saved_proposals(destination_iata, departure_date, return_date);

-- 12. SavedAlert: Account-linked El Al bonus-seat watchlists ("צייד כרטיסי בונוס")
CREATE TABLE IF NOT EXISTS saved_alerts (
    id TEXT PRIMARY KEY,                           -- UUID v4
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    alert_name TEXT NOT NULL DEFAULT '' CHECK (length(alert_name) <= 120),
    origin_iata TEXT NOT NULL DEFAULT 'TLV',
    destination_iatas_json TEXT NOT NULL CHECK (json_valid(destination_iatas_json)),          -- User-selected 1..5 airport/metro codes e.g. '["ROM","ATH"]'
    expanded_airport_iatas_json TEXT NOT NULL CHECK (json_valid(expanded_airport_iatas_json)), -- Normalized 3-letter airport IATAs via elal_rbd_client.METRO_IATA_EXPANSION e.g. '["FCO","ATH"]'
    date_selection_mode TEXT NOT NULL CHECK (date_selection_mode IN ('SPECIFIC_DATES', 'HOLIDAY_DIRECT_INTENT')),
    holiday_code TEXT,                             -- e.g. 'PESACH', 'SUKKOT'
    target_year INTEGER CHECK (target_year IS NULL OR target_year BETWEEN 2025 AND 2035),
    window_start_date TEXT NOT NULL,               -- Resolved ISO YYYY-MM-DD earliest outbound
    window_end_date TEXT NOT NULL,                 -- Resolved ISO YYYY-MM-DD latest inbound
    min_trip_nights INTEGER NOT NULL DEFAULT 4 CHECK (min_trip_nights >= 1),
    max_trip_nights INTEGER NOT NULL DEFAULT 10 CHECK (max_trip_nights >= min_trip_nights),
    required_seats INTEGER NOT NULL DEFAULT 2 CHECK (required_seats BETWEEN 1 AND 8),
    match_direction TEXT NOT NULL DEFAULT 'BOTH_DIRECTIONS' CHECK (match_direction IN (
        'BOTH_DIRECTIONS', 'ANY_DIRECTION', 'OUTBOUND_ONLY', 'INBOUND_ONLY'
    )),
    preferred_cabins_json TEXT NOT NULL DEFAULT '["ECONOMY"]', -- Subset of ECONOMY/PREMIUM/BUSINESS
    allow_split_cabin INTEGER NOT NULL DEFAULT 1 CHECK (allow_split_cabin IN (0, 1)),
    include_sundor_flights INTEGER NOT NULL DEFAULT 1 CHECK (include_sundor_flights IN (0, 1)),
    avoid_shabbat_and_yom_kippur INTEGER NOT NULL DEFAULT 0 CHECK (avoid_shabbat_and_yom_kippur IN (0, 1)),
    max_points_per_ticket INTEGER CHECK (max_points_per_ticket IS NULL OR max_points_per_ticket > 0),
    created_from_zero_bonus INTEGER NOT NULL DEFAULT 0 CHECK (created_from_zero_bonus IN (0, 1)),
    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'PAUSED', 'TRIGGERED', 'EXPIRED')),
    cooldown_hours INTEGER NOT NULL DEFAULT 24 CHECK (cooldown_hours BETWEEN 1 AND 168),
    last_checked_at TEXT,
    last_matched_fingerprint TEXT,
    last_notified_at TEXT,
    notification_count INTEGER NOT NULL DEFAULT 0 CHECK (notification_count >= 0),
    unsubscribe_token_sha256 TEXT NOT NULL UNIQUE CHECK (length(unsubscribe_token_sha256) = 64),
    notify_email INTEGER NOT NULL DEFAULT 1 CHECK (notify_email IN (0, 1)),
    last_seen_match_fingerprint TEXT,
    baseline_match_tokens_json TEXT,
    live_matches_count INTEGER NOT NULL DEFAULT 0,
    last_matched_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_saved_alerts_user_status ON saved_alerts(user_id, status, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_saved_alerts_active_window ON saved_alerts(status, window_start_date, window_end_date)
    WHERE status IN ('ACTIVE', 'TRIGGERED');

-- 14. AlertDelivery: Audit log & transient retry tracking for bonus-seat alert emails
CREATE TABLE IF NOT EXISTS alert_deliveries (
    id TEXT PRIMARY KEY,                           -- UUID v4
    alert_id TEXT NOT NULL REFERENCES saved_alerts(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    match_fingerprint TEXT NOT NULL,               -- SHA-256 of matched flight IDs + seat tiers
    matched_flights_json TEXT NOT NULL,            -- JSON summary of matched outbound/inbound flights & seat flags
    delivery_status TEXT NOT NULL CHECK (delivery_status IN (
        'SENT', 'SKIPPED_OPT_OUT', 'SKIPPED_COOLDOWN', 'FAILED_SMTP', 'TEST_OUTBOX'
    )),
    retry_count INTEGER NOT NULL DEFAULT 0 CHECK (retry_count BETWEEN 0 AND 3),
    error_code TEXT,                               -- Redacted non-PII error code if FAILED_SMTP
    sent_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_alert_deliveries_alert_time ON alert_deliveries(alert_id, sent_at DESC);
CREATE INDEX IF NOT EXISTS idx_alert_deliveries_retry ON alert_deliveries(delivery_status, retry_count, sent_at)
    WHERE delivery_status = 'FAILED_SMTP';
CREATE INDEX IF NOT EXISTS idx_alert_deliveries_status_sent ON alert_deliveries(delivery_status, sent_at);

-- 17. ElAlTuesdayDeal: Cached El Al Tuesday 50% FlyCard points-discount promotions (Economy-only periods)
CREATE TABLE IF NOT EXISTS elal_tuesday_deals (
    deal_date TEXT PRIMARY KEY,
    discount_pct INTEGER NOT NULL DEFAULT 50 CHECK (discount_pct BETWEEN 1 AND 100),
    headline_he TEXT NOT NULL DEFAULT '',
    subtitle_he TEXT NOT NULL DEFAULT '',
    periods_json TEXT NOT NULL CHECK (json_valid(periods_json)),
    source_url TEXT NOT NULL DEFAULT 'https://www.elal.com/heb/frequentflyer/deals/weeklypoints/weekly_points',
    ingestion_method TEXT NOT NULL DEFAULT 'browser_extension' CHECK (ingestion_method IN (
        'browser_extension', 'browser_paste', 'browser_dom', 'manual_api'
    )),
    raw_text_sha256 TEXT,
    scanned_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_elal_tuesday_deals_scanned ON elal_tuesday_deals(scanned_at DESC);

-- 18. FeedbackSubmission: Audit trail of visitor/user feedback & bug reports emailed to support@bonusflights.co.il
CREATE TABLE IF NOT EXISTS feedback_submissions (
    id TEXT PRIMARY KEY,
    ref_code TEXT NOT NULL UNIQUE,
    category TEXT NOT NULL CHECK (category IN ('bug', 'idea', 'general')),
    message TEXT NOT NULL CHECK (length(message) <= 2500),
    reply_email TEXT NOT NULL DEFAULT '',
    user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    is_authenticated INTEGER NOT NULL DEFAULT 0 CHECK (is_authenticated IN (0, 1)),
    locale TEXT NOT NULL DEFAULT 'he' CHECK (locale IN ('he', 'en')),
    context_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(context_json)),
    has_screenshot INTEGER NOT NULL DEFAULT 0 CHECK (has_screenshot IN (0, 1)),
    delivery_status TEXT NOT NULL DEFAULT 'PENDING' CHECK (delivery_status IN (
        'PENDING', 'SENT', 'TEST_OUTBOX', 'FAILED_SMTP', 'NOT_CONFIGURED'
    )),
    error_code TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_feedback_submissions_created ON feedback_submissions(created_at DESC);

-- 19. ElAlAwardChartSnapshot: Quarterly official EL AL Matmid / Sun d'Or award chart snapshots (`getClubAirRates`)
CREATE TABLE IF NOT EXISTS elal_award_chart_snapshots (
    sale_end_day TEXT PRIMARY KEY,
    sale_start_day TEXT NOT NULL,
    destinations_count INTEGER NOT NULL CHECK (destinations_count >= 1),
    records_json TEXT NOT NULL CHECK (json_valid(records_json)),
    source_url TEXT NOT NULL DEFAULT 'https://www.elal.com/api/bonusCal/getClubAirRates',
    ingestion_method TEXT NOT NULL DEFAULT 'browser_extension' CHECK (ingestion_method IN (
        'browser_extension', 'manual_api', 'bundled_seed'
    )),
    payload_sha256 TEXT,
    synced_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_elal_award_chart_snapshots_synced
    ON elal_award_chart_snapshots(sale_end_day DESC, updated_at DESC);

-- 20. ElAlAwardChartExpiryNotification: Atomic deduplication ledger for one-time quarterly expiry admin emails
CREATE TABLE IF NOT EXISTS elal_award_chart_expiry_notifications (
    sale_end_day TEXT PRIMARY KEY,
    delivery_status TEXT NOT NULL CHECK (delivery_status IN ('PENDING', 'SENT', 'TEST_OUTBOX', 'FAILED_SMTP')),
    recipient_email_sha256 TEXT NOT NULL DEFAULT '',
    error_code TEXT,
    sent_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- 21. AppAdminSetting: Server-persisted admin configuration & quotas
CREATE TABLE IF NOT EXISTS app_admin_settings (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL CHECK (json_valid(value_json)),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_by_user_id TEXT REFERENCES users(id) ON DELETE SET NULL
);

-- 22. EmailCampaign: Broadcast & onboarding email campaign snapshots and run counters
CREATE TABLE IF NOT EXISTS email_campaigns (
    id TEXT PRIMARY KEY,
    campaign_type TEXT NOT NULL CHECK (campaign_type IN (
        'tuesday_deal',
        'heatmap_hot_drop',
        'holiday_radar',
        'weekend_escape',
        'opt_in_invite',
        'onboarding_step_1',
        'onboarding_step_2',
        'onboarding_step_3'
    )),
    status TEXT NOT NULL DEFAULT 'DRAFT' CHECK (status IN (
        'DRAFT', 'SENDING', 'SENT', 'PARTIAL', 'FAILED', 'CANCELLED'
    )),
    subject_he TEXT NOT NULL DEFAULT '',
    subject_en TEXT NOT NULL DEFAULT '',
    preview_text_he TEXT NOT NULL DEFAULT '',
    preview_text_en TEXT NOT NULL DEFAULT '',
    intro_he TEXT NOT NULL DEFAULT '',
    intro_en TEXT NOT NULL DEFAULT '',
    html_snapshot_he TEXT NOT NULL DEFAULT '',
    html_snapshot_en TEXT NOT NULL DEFAULT '',
    plain_snapshot_he TEXT NOT NULL DEFAULT '',
    plain_snapshot_en TEXT NOT NULL DEFAULT '',
    metadata_json TEXT NOT NULL DEFAULT '{}' CHECK (json_valid(metadata_json)),
    utm_medium TEXT NOT NULL DEFAULT '',
    utm_campaign TEXT NOT NULL DEFAULT '',
    target_topic TEXT NOT NULL DEFAULT '',
    estimated_recipients INTEGER NOT NULL DEFAULT 0 CHECK (estimated_recipients >= 0),
    sent_count INTEGER NOT NULL DEFAULT 0 CHECK (sent_count >= 0),
    skipped_count INTEGER NOT NULL DEFAULT 0 CHECK (skipped_count >= 0),
    failed_count INTEGER NOT NULL DEFAULT 0 CHECK (failed_count >= 0),
    created_by_user_id TEXT REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now')),
    started_at TEXT,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_email_campaigns_type_created
    ON email_campaigns(campaign_type, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_email_campaigns_status_created
    ON email_campaigns(status, created_at DESC);

-- 23. EmailDelivery: Strict idempotent 1-to-1 delivery ledger (`UNIQUE(campaign_id, user_id)`)
CREATE TABLE IF NOT EXISTS email_deliveries (
    id TEXT PRIMARY KEY,
    campaign_id TEXT NOT NULL REFERENCES email_campaigns(id) ON DELETE CASCADE,
    user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    campaign_type TEXT NOT NULL,
    delivery_status TEXT NOT NULL CHECK (delivery_status IN (
        'SENT',
        'TEST_OUTBOX',
        'SKIPPED_OPT_OUT',
        'SKIPPED_FREQ_CAP',
        'SKIPPED_QUOTA',
        'SKIPPED_ONBOARDING_GRACE',
        'FAILED_SMTP'
    )),
    utm_medium TEXT NOT NULL DEFAULT '',
    utm_campaign TEXT NOT NULL DEFAULT '',
    locale TEXT NOT NULL DEFAULT 'he' CHECK (locale IN ('he', 'en')),
    error_code TEXT,
    sent_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(campaign_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_email_deliveries_user_sent
    ON email_deliveries(user_id, delivery_status, sent_at DESC);
CREATE INDEX IF NOT EXISTS idx_email_deliveries_status_sent
    ON email_deliveries(delivery_status, sent_at DESC);

-- 24. UserOnboardingState: Per-user automated 3-step onboarding drip tracker
CREATE TABLE IF NOT EXISTS user_onboarding_state (
    user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    enrolled_at TEXT NOT NULL DEFAULT (datetime('now')),
    step_1_sent_at TEXT,
    step_2_sent_at TEXT,
    step_2_skipped_reason TEXT,
    step_3_sent_at TEXT,
    exited_at TEXT,
    exit_reason TEXT,
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_user_onboarding_active
    ON user_onboarding_state(exited_at, enrolled_at);
