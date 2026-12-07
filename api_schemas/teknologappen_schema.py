from api_schemas.base_schema import BaseSchema


class TeknologappenSyncRead(BaseSchema):
    dry_run: bool
    created_groups: int
    linked: int
    added: int
    claimed: int
    removed: int
    failures: int
    log: list[str]
