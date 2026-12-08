-- WeatherIQ seed 003 — 10 diverse global cities (idempotent, runs after 001+002).
-- Covers all inhabited continents and diverse climate zones:
--   tropical wet/monsoon (Mumbai, Chennai), temperate oceanic (London, Sydney),
--   humid continental (New York), humid subtropical (Tokyo),
--   tropical highland (Sao Paulo, Nairobi), subarctic (Reykjavik), hot desert (Dubai).
--
-- Apply to running stack:
--   docker compose exec db psql -U postgres -d weatheriq -f /docker-entrypoint-initdb.d/003_global_cities_seed.sql
-- Or locally:
--   psql -U postgres -d weatheriq -f sql/003_global_cities_seed.sql

INSERT INTO locations (name, admin_area, country, country_code, latitude, longitude, timezone)
SELECT v.name, v.admin_area, v.country, v.country_code, v.latitude, v.longitude, v.timezone
FROM (
    VALUES
      ('Mumbai',    'Maharashtra',             'India',                'IN',  19.07283,  72.88261, 'Asia/Kolkata'),
      ('Chennai',   'Tamil Nadu',              'India',                'IN',  13.08784,  80.27847, 'Asia/Kolkata'),
      ('London',    'England',                 'United Kingdom',       'GB',  51.50740,  -0.12780, 'Europe/London'),
      ('New York',  'New York',                'United States',        'US',  40.71280, -74.00600, 'America/New_York'),
      ('Tokyo',     'Tokyo',                   'Japan',                'JP',  35.67620, 139.65030, 'Asia/Tokyo'),
      ('Sydney',    'New South Wales',         'Australia',            'AU', -33.86880, 151.20930, 'Australia/Sydney'),
      ('Sao Paulo', 'Sao Paulo',               'Brazil',               'BR', -23.55050, -46.63330, 'America/Sao_Paulo'),
      ('Nairobi',   'Nairobi County',          'Kenya',                'KE',  -1.29210,  36.82190, 'Africa/Nairobi'),
      ('Reykjavik', NULL,                      'Iceland',              'IS',  64.13550, -21.89540, 'Atlantic/Reykjavik'),
      ('Dubai',     'Dubai',                   'United Arab Emirates', 'AE',  25.20480,  55.27080, 'Asia/Dubai')
) AS v(name, admin_area, country, country_code, latitude, longitude, timezone)
WHERE NOT EXISTS (
    SELECT 1
    FROM locations l
    WHERE lower(l.name) = lower(v.name)
      AND l.country_code = v.country_code
);

INSERT INTO locations (name, admin_area, country, country_code, latitude, longitude, timezone)
SELECT v.name, v.admin_area, v.country, v.country_code, v.latitude, v.longitude, v.timezone
FROM (
    VALUES
      ('Madurai',        'Tamil Nadu',    'India', 'IN',  9.91970, 78.11940, 'Asia/Kolkata'),
      ('Coimbatore',     'Tamil Nadu',    'India', 'IN', 11.00080, 76.96330, 'Asia/Kolkata'),
      ('Tiruchirappalli','Tamil Nadu',    'India', 'IN', 10.81550, 78.69650, 'Asia/Kolkata'),
      ('Bengaluru',      'Karnataka',     'India', 'IN', 12.97910, 77.59130, 'Asia/Kolkata'),
      ('Hyderabad',      'Telangana',     'India', 'IN', 17.36170, 78.47470, 'Asia/Kolkata'),
      ('Kochi',          'Kerala',        'India', 'IN',  9.93100, 76.26700, 'Asia/Kolkata'),
      ('New Delhi',      'Delhi',         'India', 'IN', 28.66000, 77.23000, 'Asia/Kolkata'),
      ('Jaipur',         'Rajasthan',     'India', 'IN', 26.91500, 75.82000, 'Asia/Kolkata'),
      ('Ahmedabad',      'Gujarat',       'India', 'IN', 23.02190, 72.57970, 'Asia/Kolkata'),
      ('Kolkata',        'West Bengal',   'India', 'IN', 22.56750, 88.37000, 'Asia/Kolkata'),
      ('Pune',           'Maharashtra',   'India', 'IN', 18.52110, 73.85530, 'Asia/Kolkata')
) AS v(name, admin_area, country, country_code, latitude, longitude, timezone)
WHERE NOT EXISTS (
    SELECT 1
    FROM locations l
    WHERE lower(l.name) = lower(v.name)
      AND l.country_code = v.country_code
);
