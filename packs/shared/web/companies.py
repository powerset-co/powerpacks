"""Company reads from this Mac's index or the signed-in Powerset API."""

from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, Field

from packs.shared import powerset_api
from packs.search.core.company import people_sort_key
from packs.search.primitives.deep_search.person_attribution import local_network_attribution
from packs.search.primitives.local import local_resolve_companies as resolver
from packs.shared.web.search_scope import LOCAL_INDEX

_POSITION_ATTRIBUTES = [
    'person_id', 'company_id', 'position_title', 'seniority_band', 'is_current',
    'start_date_epoch', 'end_date_epoch', 'tenure_years', 'description',
]
_PROFILE_ATTRIBUTES = [
    'person_id', 'full_name', 'headline', 'linkedin_url', 'public_identifier', 'profile_picture_url',
]


class _SearchRequest(BaseModel):
    scope: str = Field(min_length=1)
    id: str | None = None
    name: str | None = None
    sort: Literal['people', 'headcount', 'name'] = 'people'
    dir: Literal['asc', 'desc'] = 'desc'
    include_people: bool = False
    include_descriptions: bool = True
    position_type: Literal['current', 'all'] = 'all'
    people_limit: int = Field(default=10, ge=1, le=2000)
    people_offset: int = Field(default=0, ge=0)
    people_query: str | None = Field(default=None, max_length=200)
    people_sort: Literal['current', 'status', 'name', 'tenure'] = 'current'
    people_dir: Literal['asc', 'desc'] = 'desc'
    limit: int = Field(default=20, ge=1, le=100)
    offset: int = Field(default=0, ge=0)


class _AttributionRequest(BaseModel):
    scope: str = Field(min_length=1)
    person_ids: list[str] = Field(default_factory=list, max_length=200)


@contextmanager
def _local_index():
    path = Path.cwd() / LOCAL_INDEX
    if not path.is_file():
        raise FileNotFoundError('No local index on this Mac')
    store = resolver.LocalDuckDBSearchStore(str(path), read_only=True)
    try:
        yield store
    finally:
        store.conn.close()


def _proxy(path: str, body: dict) -> dict:
    return powerset_api.call(Path.cwd() / '.env', '/v2/companies/' + path, body, timeout=30)


def search(body: dict) -> dict:
    request = _SearchRequest.model_validate(body)
    if request.scope != 'local':
        return _proxy('search', {**{k: v for k, v in body.items() if k != 'scope'}, 'set_id': request.scope})
    with _local_index() as store:
        return _search_local(request, store)


def _normalize_attribution(person_id: str, raw: dict[str, Any]) -> dict[str, Any]:
    return {
        'person_id': str(raw.get('person_id') or person_id),
        'sources': [
            {
                'channel': row['channel'],
                'total_interactions': int(row.get('total_interactions') or 0),
                'operator_count': int(row.get('operator_count') or 0),
            }
            for row in raw.get('sources') or []
        ],
        'operators': [
            {
                'operator_id': str(row['operator_id']),
                'operator_name': str(row['operator_name']),
                'channels': list(row.get('channels') or []),
                'gmail_interactions': row.get('gmail_interactions'),
                'message_interactions': row.get('message_interactions'),
                'gmail_account_details': [
                    {'email': account['email'], 'interactions': int(account['interactions'])}
                    for account in row.get('gmail_account_details') or []
                ],
                'warmth': row.get('warmth'),
            }
            for row in raw.get('operators') or []
        ],
        'total_interactions': int(raw.get('total_interactions') or 0),
        'warmth': raw.get('warmth'),
    }


def attribution(body: dict[str, Any]) -> dict[str, Any]:
    request = _AttributionRequest.model_validate(body)
    ids = list(dict.fromkeys(pid.strip() for pid in request.person_ids if pid.strip()))
    if not ids:
        return {'attribution': {}}
    if request.scope == 'local':
        path = Path.cwd() / LOCAL_INDEX
        if not path.is_file():
            raise FileNotFoundError('No local index on this Mac')
        raw = local_network_attribution(path, ids)
    else:
        raw = powerset_api.person_attribution(Path.cwd() / '.env', request.scope, ids)
    return {'attribution': {str(person_id): _normalize_attribution(str(person_id), row)
                            for person_id, row in raw.items()}}


def _date(epoch: int | None) -> str | None:
    return datetime.fromtimestamp(epoch, tz=timezone.utc).strftime('%Y-%m-%d') if epoch else None


def _person(positions: list[dict], profile: dict) -> dict:
    positions.sort(key=lambda row: row.get('start_date_epoch') or 0, reverse=True)
    primary = positions[0]
    total_tenure = sum(row.get('tenure_years') or 0 for row in positions)
    history = []
    for row in positions:
        history.append({
            'position_title': row.get('position_title'),
            'position_description': row.get('description'),
            'seniority_band': row.get('seniority_band'),
            'is_current': row.get('is_current'),
            'start_date': _date(row.get('start_date_epoch')),
            'end_date': _date(row.get('end_date_epoch')),
            'years': round(row['tenure_years'], 1) if row.get('tenure_years') else None,
        })
    return {
        'id': primary['person_id'], 'name': profile.get('full_name'),
        'headline': profile.get('headline'), 'linkedin_url': profile.get('linkedin_url'),
        'public_identifier': profile.get('public_identifier'),
        'profile_picture_url': profile.get('profile_picture_url'),
        'position_title': history[0]['position_title'],
        'position_description': history[0]['position_description'],
        'seniority_band': history[0]['seniority_band'],
        'is_current': history[0]['is_current'],
        'start_date': history[0]['start_date'], 'end_date': history[0]['end_date'],
        'tenure_years': round(total_tenure, 1) if total_tenure else None,
        'positions_count': len(positions), 'all_positions': history, 'network': [],
    }


def _matches_people_query(person: dict[str, Any], words: list[str]) -> bool:
    if not words:
        return True
    name = ' '.join(str(person.get('name') or '').lower().split())
    joined = ' '.join(words)
    if joined in name:
        return True
    titles = ' '.join(
        ' '.join(str(pos.get('position_title') or '').lower().split())
        for pos in (person.get('all_positions') or [])
        if pos.get('position_title')
    )
    haystack = f"{name} {' '.join(str(person.get('position_title') or '').lower().split())} {titles}".strip()
    if joined in haystack:
        return True
    parts = haystack.split()
    return all(any(part.startswith(word) for part in parts) for word in words)


def _people_sort_key(person: dict, request: _SearchRequest) -> tuple:
    return people_sort_key(
        person,
        people_sort=request.people_sort,
        people_dir=request.people_dir,
    )


def _search_local(request: _SearchRequest, store: resolver.LocalDuckDBSearchStore) -> dict[str, Any]:
    if request.id:
        rows = store.filter_only_rows_for_namespace(
            'companies', ('id', 'Eq', request.id), resolver.COMPANY_INCLUDE_ATTRIBUTES,
        )
        total = len(rows)
    else:
        # No name lists every company, most local people first. One query cuts the page and counts
        # every match, so a long list costs one page of rows. Only companies with a LinkedIn page
        # are listed; a typed-in name without one is not a company to open. The same query counts
        # each company's people, so the list reads no positions.
        listed = ('linkedin_url', 'Gt', '')
        rows, total = resolver.name_directory_lookup(request.name or '', listed, top_k=request.limit, offset=request.offset,
                                                     store=store, sort=request.sort, direction=request.dir,
                                                     current_only=request.position_type == 'current', min_people=1)
    company_ids = [row['id'] for row in rows]
    groups = defaultdict(lambda: defaultdict(list))
    profiles = {}
    if company_ids and (request.id or request.include_people):
        filters = ('company_id', 'In', company_ids)
        if request.position_type == 'current':
            filters = ('And', [filters, ('is_current', 'Eq', True)])
        position_attributes = (_POSITION_ATTRIBUTES if request.include_descriptions
                               else [attr for attr in _POSITION_ATTRIBUTES if attr != 'description'])
        positions = store.filter_only_rows_for_namespace('people', filters, position_attributes)
        for row in positions:
            groups[row['company_id']][row['person_id']].append(row)
        if request.include_people and positions:
            person_ids = list({row['person_id'] for row in positions})
            profile_rows = store.filter_only_rows_for_namespace(
                'profiles', ('person_id', 'In', person_ids), _PROFILE_ATTRIBUTES,
            )
            profiles = {row['person_id']: row for row in profile_rows}
    companies = []
    for row in rows:
        people_groups = groups[row['id']]
        people_count = row.get('people_count', len(people_groups))
        company = {
            'id': row['id'], 'name': row.get('company_name'),
            'description': row.get('description'),
            'sector_types': row.get('sector_types') or [], 'entity_types': row.get('entity_types') or [],
            'headcount': int(row['headcount']) if row.get('headcount') else None,
            'funding_total': row.get('funding_total'),
            'city': row.get('city'), 'state': row.get('state'), 'country': row.get('country'),
            'logo_url': row.get('logo_url'), 'linkedin_url': row.get('linkedin_url'),
            'investors': [], 'network': [], 'people_count': people_count,
            'people_offset': request.people_offset, 'people_limit': request.people_limit,
            'people_sort': 'current' if request.people_sort == 'status' else request.people_sort,
            'people_dir': request.people_dir,
            'people_has_more': request.people_offset + request.people_limit < people_count,
        }
        if request.include_people:
            people = [_person(positions, profiles.get(person_id, {})) for person_id, positions in people_groups.items()]
            query_words = [word for word in ' '.join(str(request.people_query or '').lower().split()).split() if word]
            if query_words:
                people = [person for person in people if _matches_people_query(person, query_words)]
                company['people_count'] = len(people)
                company['people_has_more'] = request.people_offset + request.people_limit < len(people)
            people.sort(key=lambda person: _people_sort_key(person, request),
                        reverse=request.people_dir == 'desc' and request.people_sort in ('name', 'tenure'))
            company['people'] = people[request.people_offset:request.people_offset + request.people_limit]
        companies.append(company)
    return {'companies': companies, 'total': total, 'limit': request.limit, 'offset': request.offset}
