"""Company routes over a tiny local index and a mocked cloud API."""

import asyncio
import io
import json
import urllib.error
import urllib.parse
from http import HTTPStatus
from unittest.mock import MagicMock, patch

import duckdb
import pytest

from packs.shared.web.app import AppRoutes
from packs.shared.web import companies


@pytest.fixture
def local_index(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    path = tmp_path / '.powerpacks/search-index/local-search.duckdb'
    path.parent.mkdir(parents=True)
    with duckdb.connect(str(path)) as conn:
        conn.execute('''CREATE TABLE local_companies (
            id VARCHAR, company_name VARCHAR, name_aliases_text VARCHAR,
            website_domain VARCHAR, headcount DOUBLE, city VARCHAR, linkedin_url VARCHAR)''')
        conn.execute("""INSERT INTO local_companies VALUES
            ('stripe', 'Stripe', 'Stripe payments', 'stripe.com', 100, 'Example City', 'https://www.linkedin.com/company/stripe'),
            ('stripe-copy', 'Stripe', 'Stripe payments', 'stripe.com', 50, NULL, 'https://www.linkedin.com/company/stripe-copy'),
            ('atlas', 'Atlas Labs', 'Atlas Labs mapping', 'atlas.example', 20, NULL, 'https://www.linkedin.com/company/atlas'),
            ('domain', 'Example Payments', 'Example Payments', 'paylane.com', 10, NULL, 'https://www.linkedin.com/company/paylane')""")
        conn.execute('''CREATE TABLE local_people_positions (
            id VARCHAR, person_id VARCHAR, company_id VARCHAR, position_title VARCHAR,
            is_current BOOLEAN, tenure_years DOUBLE, start_date_epoch BIGINT,
            end_date_epoch BIGINT, seniority_band VARCHAR, description VARCHAR)''')
        conn.execute("""INSERT INTO local_people_positions VALUES
            ('a-old', 'a', 'stripe', 'Engineer', false, 2, 1577836800, 1640995200, 'senior', 'Built things'),
            ('a-new', 'a', 'stripe', 'Director', true, 3, 1640995200, NULL, 'director', 'Leads things'),
            ('b-old', 'b', 'stripe', 'Founder', false, 7, 1262304000, 1483228800, 'founder', NULL),
            ('c-new', 'c', 'atlas', 'Engineer', true, 1, 1640995200, NULL, 'senior', NULL),
            ('d-new', 'd', 'stripe-copy', 'Analyst', true, 1, 1640995200, NULL, 'mid', NULL),
            ('e-new', 'e', 'domain', 'Operator', true, 1, 1640995200, NULL, 'mid', NULL)""")
        conn.execute('''CREATE TABLE local_person_profiles (
            id VARCHAR, person_id VARCHAR, full_name VARCHAR, headline VARCHAR,
            linkedin_url VARCHAR, public_identifier VARCHAR,
            source_channels VARCHAR[], interaction_counts JSON, total_interactions BIGINT)''')
        conn.execute("""INSERT INTO local_person_profiles VALUES
            ('a', 'a', 'Jordan Bravo', 'Builder', 'https://linkedin.com/in/jordan-bravo', 'jordan-bravo',
             ['gmail_msgvault', 'imessage', 'linkedin_csv'], '{"gmail": 10, "imessage": 2}', 12),
            ('b', 'b', 'Casey Example', 'Founder', 'https://linkedin.com/in/casey-example', 'casey-example',
             [], NULL, NULL),
            ('c', 'c', 'Sam Example', NULL, NULL, NULL,
             ['whatsapp'], '{"whatsapp": 4}', 4),
            ('d', 'd', 'Riley Example', NULL, NULL, NULL,
             [], NULL, NULL),
            ('e', 'e', 'Alex Example', NULL, NULL, NULL,
             [], NULL, NULL)""")
    return path


def request(path, body=None):
    handler = MagicMock()
    handler.rfile = io.BytesIO(json.dumps(body).encode())
    handler.headers = {'Content-Length': str(len(handler.rfile.getvalue()))}
    route = AppRoutes().get if body is None else AppRoutes().post
    assert route(handler, urllib.parse.urlparse(path))
    raw = handler.wfile.write.call_args.args[0]
    return handler.send_response.call_args.args[0], raw


@pytest.mark.parametrize(('query', 'name'), [
    ('Stripe', 'Stripe'), ('Stri', 'Stripe'), ('stripe.COM', 'Stripe'),
    ('Labs', 'Atlas Labs'), ('mapping', None), ('strpie', 'Stripe'),
    ('PAYLANE', 'Example Payments'), ('paylane.com', 'Example Payments'),
    ('paylnae', 'Example Payments'), ('unrelatedzzzz', None),
])
def test_local_name_search(local_index, query, name):
    status, raw = request('/api/companies/search', {'scope': 'local', 'name': query})
    assert status == HTTPStatus.OK
    rows = json.loads(raw)['companies']
    assert (rows[0]['name'] if rows else None) == name


@pytest.mark.parametrize('name', [None, '', '  '])
def test_no_name_lists_every_company_with_the_true_total(local_index, name):
    with duckdb.connect(str(local_index)) as conn:
        conn.executemany('INSERT INTO local_companies (id, company_name, linkedin_url) VALUES (?, ?, ?)',
                         [(f'company-{i}', f'Example {i}', f'https://www.linkedin.com/company/{i}')
                          for i in range(15)])
        conn.executemany(
            'INSERT INTO local_people_positions (id, person_id, company_id, is_current) VALUES (?, ?, ?, true)',
            [(f'pos-{i}', f'p-{i}', f'company-{i}') for i in range(15)],
        )
        # A typed-in company without a LinkedIn page is not listed.
        conn.execute("INSERT INTO local_companies (id, company_name) VALUES ('typed', 'Typed In')")
        conn.execute("INSERT INTO local_people_positions (id, person_id, company_id) VALUES ('pos-typed', 'pt', 'typed')")
        # A company with zero local people is not listed either.
        conn.execute(
            "INSERT INTO local_companies (id, company_name, linkedin_url) "
            "VALUES ('empty-co', 'Empty Co', 'https://www.linkedin.com/company/empty-co')"
        )
    body = {'scope': 'local', 'limit': 5, 'offset': 5}
    if name is not None:
        body['name'] = name
    result = companies.search(body)
    assert (result['total'], len(result['companies'])) == (19, 5)
    first = companies.search({**body, 'offset': 0})['companies']
    # Most local people first: Stripe (2), then 1-person companies by headcount (stripe-copy, atlas, domain).
    assert [row['id'] for row in first[:2]] == ['stripe', 'stripe-copy']
    assert companies.search({'scope': 'local', 'name': 'Empty Co'})['companies'] == []


def test_hides_zero_people_companies_and_after_person_deletion(local_index):
    from packs.indexing.lib.drop_people import drop_people

    with duckdb.connect(str(local_index)) as conn:
        conn.execute(
            "INSERT INTO local_companies (id, company_name, headcount, linkedin_url) "
            "VALUES ('ghost', 'Ghost Corp', 50000, 'https://www.linkedin.com/company/ghost')"
        )
    # Company with 0 people is hidden from both directory listing and name search.
    listed = companies.search({'scope': 'local', 'position_type': 'all'})
    assert 'ghost' not in [row['id'] for row in listed['companies']]
    assert companies.search({'scope': 'local', 'name': 'Ghost Corp'})['companies'] == []

    # Deleting the only person at Atlas Labs ('c') immediately hides Atlas Labs from Local Companies.
    assert drop_people(local_index, set(), person_ids={'c'}) == 1
    after = companies.search({'scope': 'local', 'position_type': 'all'})
    assert 'atlas' not in [row['id'] for row in after['companies']]
    assert companies.search({'scope': 'local', 'name': 'Atlas Labs'})['companies'] == []

    # Past-only company shows under position_type='all' and hides under position_type='current'.
    with duckdb.connect(str(local_index)) as conn:
        conn.execute(
            "INSERT INTO local_people_positions (id, person_id, company_id, is_current) "
            "VALUES ('g-past', 'b', 'ghost', false)"
        )
    assert companies.search({'scope': 'local', 'name': 'Ghost Corp', 'position_type': 'current'})['companies'] == []
    found_all = companies.search({'scope': 'local', 'name': 'Ghost Corp', 'position_type': 'all'})['companies']
    assert [row['id'] for row in found_all] == ['ghost']
    assert found_all[0]['people_count'] == 1


def test_no_name_orders_by_people_then_headcount(local_index):
    # A blank domain is no match for an empty name; it used to put these rows first.
    with duckdb.connect(str(local_index)) as conn:
        conn.execute("""INSERT INTO local_companies (id, company_name, website_domain, headcount, linkedin_url) VALUES
            ('blank', 'Blank Domain', '', 5000, 'https://www.linkedin.com/company/blank'),
            ('big', 'Zeta Defense', 'zeta.example', 90000, 'https://www.linkedin.com/company/zeta')""")
        conn.execute("""INSERT INTO local_people_positions (id, person_id, company_id) VALUES
            ('x1', 'x', 'blank'), ('z1', 'z', 'big')""")
    rows = companies.search({'scope': 'local', 'position_type': 'all'})['companies']
    assert [row['id'] for row in rows] == ['stripe', 'big', 'blank', 'stripe-copy', 'atlas', 'domain']


def test_the_list_counts_and_orders_by_the_people_it_shows(local_index):
    # Three people left Atlas Labs: they count with "all positions", and not among the current.
    with duckdb.connect(str(local_index)) as conn:
        conn.execute("""INSERT INTO local_people_positions (id, person_id, company_id, is_current) VALUES
            ('p1', 'p1', 'atlas', false), ('p2', 'p2', 'atlas', false), ('p3', 'p3', 'atlas', false)""")
    current = companies.search({'scope': 'local', 'position_type': 'current'})['companies']
    everyone = companies.search({'scope': 'local', 'position_type': 'all'})['companies']
    assert current[0]['id'] == 'stripe' and everyone[0]['id'] == 'atlas'
    counts = {row['id']: row['people_count'] for row in current}
    assert everyone[0]['people_count'] == counts['atlas'] + 3


@pytest.mark.parametrize(('sort', 'direction', 'expected'), [
    ('headcount', 'asc', ['domain', 'atlas', 'stripe-copy', 'stripe']),
    ('headcount', 'desc', ['stripe', 'stripe-copy', 'atlas', 'domain']),
    ('name', 'asc', ['atlas', 'domain', 'stripe', 'stripe-copy']),
    ('people', 'asc', ['domain', 'atlas', 'stripe-copy', 'stripe']),
])
def test_no_name_sorts_by_the_asked_column(local_index, sort, direction, expected):
    rows = companies.search({'scope': 'local', 'sort': sort, 'dir': direction})['companies']
    assert [row['id'] for row in rows] == expected

@pytest.mark.parametrize(('query', 'minimum', 'expected'), [
    ('Stripe', 75, ['stripe']), ('mapping', 0, ['atlas']),
    ('Stri', 75, ['stripe']), ('strpie', 75, ['stripe']),
])
def test_cli_name_lookup_keeps_tiers_and_filters(local_index, query, minimum, expected):
    backend = companies.resolver.local_backend
    backend.configure_local_backend(local_index)
    try:
        rows = asyncio.run(companies.resolver.company_rows_for_names(
            [query], ('headcount', 'Gt', minimum), top_k=10,
        ))
        assert [row['id'] for row in rows] == expected
    finally:
        backend._local_store_for_path.cache_clear()
        backend.configure_local_backend(None)


@pytest.mark.parametrize('operation', ['search', 'drilldown'])
def test_local_request_releases_database(local_index, operation):
    companies.search({'scope': 'local', 'name': 'Stri',
                      'id': 'stripe' if operation == 'drilldown' else None,
                      'include_people': operation == 'drilldown'})
    with duckdb.connect(str(local_index)) as conn:
        assert conn.execute('SELECT count(*) FROM local_companies').fetchone()[0] == 4


def test_directory_tiers_and_distinct_people_ties(local_index):
    with duckdb.connect(str(local_index)) as conn:
        conn.execute("""INSERT INTO local_companies (id, company_name, website_domain, linkedin_url) VALUES
            ('micro', 'Micro', NULL, 'https://www.linkedin.com/company/micro'),
            ('microsoft', 'Microsoft', 'microsoft.com', 'https://www.linkedin.com/company/microsoft'),
            ('micro-labs', 'Micro Labs', NULL, 'https://www.linkedin.com/company/micro-labs'),
            ('micro-tools', 'Micro Tools', NULL, 'https://www.linkedin.com/company/micro-tools'),
            ('word', 'Example Micro', NULL, 'https://www.linkedin.com/company/word'),
            ('typo', 'Micor', NULL, 'https://www.linkedin.com/company/typo')""")
        conn.execute("""INSERT INTO local_people_positions (id, person_id, company_id) VALUES
            ('mc1', 'a', 'micro'),
            ('m1', 'a', 'microsoft'), ('m2', 'b', 'microsoft'),
            ('l1', 'a', 'micro-labs'), ('l2', 'a', 'micro-labs'), ('l3', 'a', 'micro-labs'),
            ('t1', 'a', 'micro-tools'),
            ('w1', 'a', 'word'), ('w2', 'b', 'word'), ('w3', 'c', 'word'),
            ('ty1', 'a', 'typo')""")
    expected = ['micro', 'microsoft', 'micro-labs', 'micro-tools', 'word', 'typo']
    found = companies.search({'scope': 'local', 'name': 'MICRO', 'position_type': 'all'})['companies']
    assert [row['id'] for row in found] == expected


def test_directory_prefix_without_exact_match(local_index):
    with duckdb.connect(str(local_index)) as conn:
        conn.execute("INSERT INTO local_companies (id, company_name, linkedin_url) VALUES "
                     "('microsoft', 'Microsoft', 'https://www.linkedin.com/company/microsoft')")
        conn.execute("INSERT INTO local_people_positions (id, person_id, company_id) VALUES ('m1', 'a', 'microsoft')")
    assert companies.search({'scope': 'local', 'name': 'Micro'})['companies'][0]['id'] == 'microsoft'


def test_local_list_and_drilldown(local_index):
    status, raw = request('/api/companies/search', {'scope': 'local', 'name': 'Stripe', 'limit': 1})
    result = json.loads(raw)
    assert status == HTTPStatus.OK
    assert (result['total'], result['limit'], result['offset']) == (2, 1, 0)
    row = result['companies'][0]
    assert row['id'] == 'stripe'
    assert row['people_count'] == 2
    assert 'people' not in row
    assert row['network'] == row['investors'] == []
    status, raw = request('/api/companies/search', {
        'scope': 'local', 'id': 'stripe', 'include_people': True,
        'position_type': 'all', 'people_sort': 'name', 'people_dir': 'asc', 'people_limit': 1,
    })
    row = json.loads(raw)['companies'][0]
    assert (row['people_count'], row['people_has_more']) == (2, True)
    assert row['people'][0]['name'] == 'Casey Example'
    result = companies.search({'scope': 'local', 'id': 'stripe', 'include_people': True,
                               'position_type': 'all', 'people_sort': 'name', 'people_dir': 'asc',
                               'people_offset': 1, 'people_limit': 1})
    row = result['companies'][0]
    assert row['people_has_more'] is False
    person = row['people'][0]
    assert person['id'] == 'a'
    assert person['tenure_years'] == 5
    assert person['positions_count'] == 2
    assert person['position_title'] == 'Director'
    assert person['start_date'] == '2022-01-01'
    assert person['end_date'] is None
    assert person['is_current'] is True
    assert person['public_identifier'] == 'jordan-bravo'
    assert person['linkedin_url'] == 'https://linkedin.com/in/jordan-bravo'
    assert person['network'] == []
    assert person['all_positions'][1]['end_date'] == '2022-01-01'
    assert person['all_positions'][0]['position_description'] == 'Leads things'


@pytest.mark.parametrize(('sort', 'direction', 'first'), [
    ('current', 'desc', 'a'), ('status', 'asc', 'b'),
    ('tenure', 'desc', 'b'), ('tenure', 'asc', 'a'), ('name', 'desc', 'a'),
])
def test_local_people_sort(local_index, sort, direction, first):
    result = companies.search({'scope': 'local', 'id': 'stripe', 'include_people': True,
                               'position_type': 'all', 'people_sort': sort, 'people_dir': direction})
    assert result['companies'][0]['people'][0]['id'] == first


def test_no_local_index_is_conflict(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    status, raw = request('/api/companies/search', {'scope': 'local', 'name': 'Stripe'})
    assert status == HTTPStatus.CONFLICT
    assert b'No local index on this Mac' in raw


def test_cloud_proxy():
    body = {'scope': 'set-example', 'set_id': 'ignored', 'name': 'Stripe', 'include_people': True,
            'include_descriptions': False,
            'position_type': 'all', 'people_limit': 2, 'people_offset': 1,
            'people_sort': 'name', 'people_dir': 'asc', 'limit': 3, 'offset': 2}
    cloud = {'companies': [{'id': 'cloud-id', 'people_count': 9}], 'total': 1, 'limit': 3, 'offset': 2}
    response = MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(cloud).encode()
    with patch('packs.powerset.primitives.pull_runtime_keys.pull_runtime_keys.bearer_token', return_value='test-token'), \
         patch('packs.powerset.primitives.pull_runtime_keys.pull_runtime_keys.api_base', return_value='https://api.example'), \
         patch('urllib.request.urlopen', return_value=response) as upstream:
        status, raw = request('/api/companies/search', body)
        assert status == HTTPStatus.OK
        assert json.loads(raw) == cloud
        sent = upstream.call_args.args[0]
        assert sent.full_url == 'https://api.example/v2/companies/search'
        assert sent.get_header('Authorization') == 'Bearer test-token'
        assert json.loads(sent.data) == {**{k: v for k, v in body.items() if k != 'scope'}, 'set_id': 'set-example'}
        upstream.side_effect = urllib.error.HTTPError(sent.full_url, 503, 'Unavailable', {}, io.BytesIO(b'{"detail":"directory unavailable"}'))
        status, raw = request('/api/companies/search', {'scope': 'set-example', 'limit': 3})
        assert status == HTTPStatus.SERVICE_UNAVAILABLE
        assert json.loads(raw) == {'detail': 'directory unavailable'}


def test_local_include_descriptions_false_skips_position_description(local_index):
    result = companies.search({
        'scope': 'local', 'id': 'stripe', 'include_people': True,
        'include_descriptions': False, 'position_type': 'current',
    })
    person = result['companies'][0]['people'][0]
    assert person['id'] == 'a'
    assert person['position_description'] is None
    assert person['all_positions'][0]['position_description'] is None


def test_local_attribution(local_index):
    local_index.with_name('manifest.json').write_text(json.dumps({'operator_id': 'owner-1'}))
    owner = local_index.parent.parent / 'deep-context' / 'owner.json'
    owner.parent.mkdir(parents=True)
    owner.write_text(json.dumps({'name': 'Alex Owner'}))

    status, raw = request('/api/companies/attribution', {
        'scope': 'local', 'person_ids': ['a', '', 'a', 'b', 'missing'],
    })
    assert status == HTTPStatus.OK
    payload = json.loads(raw)
    assert set(payload['attribution']) == {'a', 'b'}
    assert payload['attribution']['a'] == {
        'person_id': 'a',
        'sources': [
            {'channel': 'gmail', 'total_interactions': 10, 'operator_count': 1},
            {'channel': 'imessage', 'total_interactions': 2, 'operator_count': 1},
            {'channel': 'linkedin', 'total_interactions': 0, 'operator_count': 1},
        ],
        'operators': [{
            'operator_id': 'owner-1',
            'operator_name': 'Alex Owner',
            'channels': ['gmail', 'imessage', 'linkedin'],
            'gmail_interactions': 10,
            'message_interactions': 2,
            'gmail_account_details': [],
            'warmth': None,
        }],
        'total_interactions': 12,
        'warmth': None,
    }
    assert payload['attribution']['b']['sources'] == []
    assert payload['attribution']['b']['total_interactions'] == 0
    # Python helper returns lists (not tuples) cleanly too.
    direct = companies.attribution({'scope': 'local', 'person_ids': ['a']})
    assert isinstance(direct['attribution']['a']['sources'], list)
    assert isinstance(direct['attribution']['a']['operators'], list)
    assert isinstance(direct['attribution']['a']['operators'][0]['channels'], list)
    assert isinstance(direct['attribution']['a']['operators'][0]['gmail_account_details'], list)


def test_cloud_attribution():
    cloud_rows = [
        {
            'person_id': 'p1',
            'sources': [{'channel': 'gmail', 'total_interactions': 14, 'operator_count': 1}],
            'operators': [{
                'operator_id': 'op-1',
                'operator_name': 'Morgan Example',
                'channels': ['gmail'],
                'gmail_interactions': 14,
                'gmail_account_details': [{'email': 'morgan@example.com', 'interactions': 14}],
                'warmth': 3.4,
            }],
            'total_interactions': 14,
            'warmth': 3.4,
        },
        {
            'person_id': 'p2',
            'sources': [{'channel': 'linkedin', 'total_interactions': 0, 'operator_count': 1}],
            'operators': [{
                'operator_id': 'op-2',
                'operator_name': 'Riley Example',
                'channels': ['linkedin'],
            }],
            'total_interactions': 0,
        },
    ]
    response = MagicMock()
    response.__enter__.return_value.read.return_value = json.dumps(cloud_rows).encode()
    with patch('packs.powerset.primitives.pull_runtime_keys.pull_runtime_keys.bearer_token', return_value='test-token'), \
         patch('packs.powerset.primitives.pull_runtime_keys.pull_runtime_keys.api_base', return_value='https://api.example'), \
         patch('urllib.request.urlopen', return_value=response) as upstream:
        status, raw = request('/api/companies/attribution', {
            'scope': 'set-example', 'person_ids': ['p1', '', 'p2', 'p1'],
        })
        assert status == HTTPStatus.OK
        sent = upstream.call_args.args[0]
        assert sent.full_url == 'https://api.example/v2/sets/set-example/person-attribution'
        assert sent.get_header('Authorization') == 'Bearer test-token'
        assert json.loads(sent.data) == {'person_ids': ['p1', 'p2']}
        assert json.loads(raw) == {
            'attribution': {
                'p1': {
                    'person_id': 'p1',
                    'sources': [{'channel': 'gmail', 'total_interactions': 14, 'operator_count': 1}],
                    'operators': [{
                        'operator_id': 'op-1',
                        'operator_name': 'Morgan Example',
                        'channels': ['gmail'],
                        'gmail_interactions': 14,
                        'message_interactions': None,
                        'gmail_account_details': [{'email': 'morgan@example.com', 'interactions': 14}],
                        'warmth': 3.4,
                    }],
                    'total_interactions': 14,
                    'warmth': 3.4,
                },
                'p2': {
                    'person_id': 'p2',
                    'sources': [{'channel': 'linkedin', 'total_interactions': 0, 'operator_count': 1}],
                    'operators': [{
                        'operator_id': 'op-2',
                        'operator_name': 'Riley Example',
                        'channels': ['linkedin'],
                        'gmail_interactions': None,
                        'message_interactions': None,
                        'gmail_account_details': [],
                        'warmth': None,
                    }],
                    'total_interactions': 0,
                    'warmth': None,
                },
            },
        }


def test_attribution_empty_ids_and_missing_local_index(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with patch('urllib.request.urlopen') as upstream:
        status, raw = request('/api/companies/attribution', {'scope': 'set-example', 'person_ids': ['', '   ']})
        assert status == HTTPStatus.OK
        assert json.loads(raw) == {'attribution': {}}
        upstream.assert_not_called()

    status, raw = request('/api/companies/attribution', {'scope': 'local', 'person_ids': ['a']})
    assert status == HTTPStatus.CONFLICT
    assert b'No local index on this Mac' in raw

    status, raw = request('/api/companies/attribution', {'scope': '', 'person_ids': ['a']})
    assert status == HTTPStatus.BAD_REQUEST


def test_companies_page_shell():
    status, raw = request('/companies')
    assert status == HTTPStatus.OK
    assert b"src='/app/assets/app.js'" in raw
