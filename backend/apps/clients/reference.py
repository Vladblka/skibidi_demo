"""Справочники профиля компании — единственный источник правды.

Значения (`value`) стабильные латинские/snake_case и хранятся в БД; подписи (`label`) —
русские и показываются в форме регистрации и админке. Списки отдаёт публичная ручка
`GET /api/auth/reference`; бэкенд и ML валидируют вход по этим же значениям.
"""


def _items(*rows: tuple[str, str]) -> list[dict]:
    return [{"value": value, "label": label} for value, label in rows]


INDUSTRIES = _items(
    ("agriculture", "Сельское хозяйство"),
    ("mining", "Добыча полезных ископаемых"),
    ("manufacturing", "Производство"),
    ("energy_utilities", "Энергетика и ЖКХ"),
    ("construction", "Строительство"),
    ("wholesale", "Оптовая торговля"),
    ("retail", "Розничная торговля"),
    ("transport_logistics", "Транспорт и логистика"),
    ("hotels_food", "Гостиницы и общепит"),
    ("it_telecom", "IT и связь"),
    ("finance_insurance", "Финансы и страхование"),
    ("real_estate", "Недвижимость"),
    ("professional_services", "Профессиональные услуги"),
    ("science_education", "Наука и образование"),
    ("healthcare", "Здравоохранение"),
    ("culture_sport", "Культура и спорт"),
    ("public_nonprofit", "Госсектор и НКО"),
    ("other", "Другое"),
)

# 85 субъектов РФ: 22 республики, 9 краёв, 46 областей, 4 автономных округа,
# 1 автономная область, 3 города федерального значения.
REGIONS = _items(
    # республики
    ("adygea", "Республика Адыгея"),
    ("altai_republic", "Республика Алтай"),
    ("bashkortostan", "Республика Башкортостан"),
    ("buryatia", "Республика Бурятия"),
    ("dagestan", "Республика Дагестан"),
    ("ingushetia", "Республика Ингушетия"),
    ("kabardino_balkaria", "Кабардино-Балкарская Республика"),
    ("kalmykia", "Республика Калмыкия"),
    ("karachay_cherkessia", "Карачаево-Черкесская Республика"),
    ("karelia", "Республика Карелия"),
    ("khakassia", "Республика Хакасия"),
    ("komi", "Республика Коми"),
    ("mari_el", "Республика Марий Эл"),
    ("mordovia", "Республика Мордовия"),
    ("north_ossetia", "Республика Северная Осетия — Алания"),
    ("sakha", "Республика Саха (Якутия)"),
    ("tatarstan", "Республика Татарстан"),
    ("tuva", "Республика Тыва"),
    ("udmurtia", "Удмуртская Республика"),
    ("chechnya", "Чеченская Республика"),
    ("chuvashia", "Чувашская Республика"),
    ("crimea", "Республика Крым"),
    # края
    ("altai_krai", "Алтайский край"),
    ("kamchatka", "Камчатский край"),
    ("khabarovsk", "Хабаровский край"),
    ("krasnodar", "Краснодарский край"),
    ("krasnoyarsk", "Красноярский край"),
    ("perm", "Пермский край"),
    ("primorsky", "Приморский край"),
    ("stavropol", "Ставропольский край"),
    ("zabaykalsky", "Забайкальский край"),
    # области
    ("amur", "Амурская область"),
    ("arkhangelsk", "Архангельская область"),
    ("astrakhan", "Астраханская область"),
    ("belgorod", "Белгородская область"),
    ("bryansk", "Брянская область"),
    ("chelyabinsk", "Челябинская область"),
    ("irkutsk", "Иркутская область"),
    ("ivanovo", "Ивановская область"),
    ("kaliningrad", "Калининградская область"),
    ("kaluga", "Калужская область"),
    ("kemerovo", "Кемеровская область"),
    ("kirov", "Кировская область"),
    ("kostroma", "Костромская область"),
    ("kurgan", "Курганская область"),
    ("kursk", "Курская область"),
    ("leningrad", "Ленинградская область"),
    ("lipetsk", "Липецкая область"),
    ("magadan", "Магаданская область"),
    ("moscow_oblast", "Московская область"),
    ("murmansk", "Мурманская область"),
    ("nizhny_novgorod", "Нижегородская область"),
    ("novgorod", "Новгородская область"),
    ("novosibirsk", "Новосибирская область"),
    ("omsk", "Омская область"),
    ("orenburg", "Оренбургская область"),
    ("oryol", "Орловская область"),
    ("penza", "Пензенская область"),
    ("pskov", "Псковская область"),
    ("rostov", "Ростовская область"),
    ("ryazan", "Рязанская область"),
    ("sakhalin", "Сахалинская область"),
    ("samara", "Самарская область"),
    ("saratov", "Саратовская область"),
    ("smolensk", "Смоленская область"),
    ("sverdlovsk", "Свердловская область"),
    ("tambov", "Тамбовская область"),
    ("tomsk", "Томская область"),
    ("tula", "Тульская область"),
    ("tver", "Тверская область"),
    ("tyumen", "Тюменская область"),
    ("ulyanovsk", "Ульяновская область"),
    ("vladimir", "Владимирская область"),
    ("volgograd", "Волгоградская область"),
    ("vologda", "Вологодская область"),
    ("voronezh", "Воронежская область"),
    ("yaroslavl", "Ярославская область"),
    # автономные округа
    ("chukotka", "Чукотский автономный округ"),
    ("khanty_mansi", "Ханты-Мансийский автономный округ — Югра"),
    ("nenets", "Ненецкий автономный округ"),
    ("yamalo_nenets", "Ямало-Ненецкий автономный округ"),
    # автономная область
    ("jewish_ao", "Еврейская автономная область"),
    # города федерального значения
    ("moscow", "Москва"),
    ("saint_petersburg", "Санкт-Петербург"),
    ("sevastopol", "Севастополь"),
)

ORG_TYPES = _items(
    ("ooo", "ООО"),
    ("ao", "АО"),
    ("pao", "ПАО"),
    ("ip", "ИП"),
    ("gup_mup", "ГУП / МУП"),
    ("nko", "НКО"),
    ("other", "Другое"),
)

WORKERS_BANDS = _items(
    ("up_to_15", "до 15"),
    ("16_100", "16–100"),
    ("101_250", "101–250"),
    ("251_1000", "251–1000"),
    ("over_1000", "более 1000"),
)

AGE_BANDS = _items(
    ("less_than_1", "менее 1 года"),
    ("1_3", "1–3 года"),
    ("3_5", "3–5 лет"),
    ("5_10", "5–10 лет"),
    ("over_10", "более 10 лет"),
)

PRODUCTS = _items(
    ("rko", "РКО"),
    ("guarantees", "Банковские гарантии"),
    ("loans", "Кредиты"),
    ("leasing", "Лизинг"),
    ("deposits", "Депозиты"),
    ("payroll", "Зарплатный проект"),
    ("factoring", "Факторинг"),
)

# Топ-30 торговых партнёров + «Другая» (для неё в форме доступен свободный ввод).
COUNTRIES = _items(
    ("china", "Китай"),
    ("turkey", "Турция"),
    ("india", "Индия"),
    ("belarus", "Беларусь"),
    ("kazakhstan", "Казахстан"),
    ("uae", "ОАЭ"),
    ("brazil", "Бразилия"),
    ("south_korea", "Южная Корея"),
    ("germany", "Германия"),
    ("italy", "Италия"),
    ("netherlands", "Нидерланды"),
    ("poland", "Польша"),
    ("france", "Франция"),
    ("japan", "Япония"),
    ("usa", "США"),
    ("uzbekistan", "Узбекистан"),
    ("armenia", "Армения"),
    ("kyrgyzstan", "Киргизия"),
    ("azerbaijan", "Азербайджан"),
    ("tajikistan", "Таджикистан"),
    ("mongolia", "Монголия"),
    ("vietnam", "Вьетнам"),
    ("egypt", "Египет"),
    ("iran", "Иран"),
    ("saudi_arabia", "Саудовская Аравия"),
    ("serbia", "Сербия"),
    ("czechia", "Чехия"),
    ("hungary", "Венгрия"),
    ("finland", "Финляндия"),
    ("lithuania", "Литва"),
    ("other", "Другая"),
)

CL_TYPES = _items(
    ("active", "действующий"),
    ("potential", "потенциальный"),
)

# Приоритеты по ролям: эти темы выносятся наверх и подсказываются ML.
ROLE_FOCUS = {
    "cfo":        ["ключевая ставка", "кредиты", "лизинг", "финансирование", "инфляция"],
    "treasurer":  ["курсы валют", "платежи", "контрагенты", "ФТС", "экспорт", "импорт"],
    "owner":      ["стратегия", "группа компаний", "бенефициары", "экспорт", "регулирование"],
    "ceo":        ["регулирование", "рынок", "конкуренты", "стратегия"],
    "accountant": ["налоги", "регулирование", "зарплатный проект", "бухгалтерская отчётность"],
    "c_level":    ["рынок", "регулирование", "стратегия"],
}

ROLES = _items(
    ("owner", "Собственник"),
    ("ceo", "Генеральный директор"),
    ("cfo", "Финансовый директор"),
    ("treasurer", "Руководитель казначейства"),
    ("accountant", "Главный бухгалтер"),
    ("c_level", "Другой C-level"),
)


def _values(items: list[dict]) -> set[str]:
    return {item["value"] for item in items}


def _labels(items: list[dict]) -> dict[str, str]:
    return {item["value"]: item["label"] for item in items}


INDUSTRY_VALUES = _values(INDUSTRIES)
REGION_VALUES = _values(REGIONS)
ORG_TYPE_VALUES = _values(ORG_TYPES)
WORKERS_BAND_VALUES = _values(WORKERS_BANDS)
AGE_BAND_VALUES = _values(AGE_BANDS)
PRODUCT_VALUES = _values(PRODUCTS)
COUNTRY_VALUES = _values(COUNTRIES)
CL_TYPE_VALUES = _values(CL_TYPES)
ROLE_VALUES = _values(ROLES)

INDUSTRY_LABELS = _labels(INDUSTRIES)
REGION_LABELS = _labels(REGIONS)
ORG_TYPE_LABELS = _labels(ORG_TYPES)
WORKERS_BAND_LABELS = _labels(WORKERS_BANDS)
AGE_BAND_LABELS = _labels(AGE_BANDS)
PRODUCT_LABELS = _labels(PRODUCTS)
COUNTRY_LABELS = _labels(COUNTRIES)
CL_TYPE_LABELS = _labels(CL_TYPES)
ROLE_LABELS = _labels(ROLES)


def reference_payload() -> dict:
    """Все справочники одним ответом для формы регистрации."""
    return {
        "industries": INDUSTRIES,
        "regions": REGIONS,
        "org_types": ORG_TYPES,
        "workers_bands": WORKERS_BANDS,
        "age_bands": AGE_BANDS,
        "products": PRODUCTS,
        "countries": COUNTRIES,
        "cl_types": CL_TYPES,
        "roles": ROLES,
        "role_focus": ROLE_FOCUS,
    }
