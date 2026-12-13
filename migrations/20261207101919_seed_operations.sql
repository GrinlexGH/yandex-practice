-- migrate:up

INSERT INTO operations (code, name, category)
VALUES
    ('battery_replacement',       'Замена аккумулятора',                'ремонт ноутбуков'),
    ('thermal_paste_replacement', 'Замена термопасты',                  'ремонт ноутбуков'),
    ('windows_installation',      'Установка Windows',                  'ремонт ноутбуков'),
    ('dust_cleaning',             'Чистка ноутбука от пыли (продувка)', 'ремонт ноутбуков'),
    ('ram_replacement',           'Замена ОЗУ',                         'ремонт ноутбуков')
ON CONFLICT (code) DO NOTHING;


-- migrate:down

DELETE FROM operations
WHERE code IN (
    'battery_replacement',
    'thermal_paste_replacement',
    'windows_installation',
    'dust_cleaning',
    'ram_replacement'
);
