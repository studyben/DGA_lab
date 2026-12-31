"""Public application interface for official asset identity and history."""
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone, date
from dga.shared.business_time import bounds
from enum import StrEnum
from typing import Callable, Protocol
from uuid import UUID

from sqlalchemy import Connection, Engine, text
from pydantic import ValidationError

from .dashboard import DashboardQuery, EquipmentQuery

from dga.shared.auth.public import ActorContext, AuditTrail, require_permission
from dga.shared.contracts import ModuleDescriptor

MODULE = ModuleDescriptor(code='assets', label='资产管理')


def access_context(actor: ActorContext) -> dict:
    require_permission(actor, 'assets.read')
    return {'module': MODULE.code, 'actor_id': str(actor.user_id)}


class AssetQueryError(Exception):
    """Stable error raised when an asset query cannot be answered safely."""

    def __init__(self, code: str, status: int = 422):
        self.code = code
        self.status = status
        super().__init__(code)


class SiteExportAction(StrEnum):
    PREPARED = 'SITE_EXPORT_PREPARED'


class AssetType(StrEnum):
    WHOLE_UNIT = 'WHOLE_UNIT'
    TRANSFORMER = 'TRANSFORMER'


class LifecycleStatus(StrEnum):
    UNDER_REPAIR = 'UNDER_REPAIR'
    SPARE = 'SPARE'
    COMMISSIONING = 'COMMISSIONING'
    IN_SERVICE = 'IN_SERVICE'
    OUT_OF_SERVICE = 'OUT_OF_SERVICE'
    RETIRED = 'RETIRED'
    MERGED = 'MERGED'


class MatchReason(StrEnum):
    EXACT_SERIAL = 'EXACT_SERIAL'
    SERIAL_PREFIX = 'SERIAL_PREFIX'
    SERIAL_CONTAINS = 'SERIAL_CONTAINS'


@dataclass(frozen=True)
class FormalAsset:
    id: UUID
    system_asset_number: str
    asset_type: AssetType
    serial_number: str
    model: str | None
    material_number: str | None
    lifecycle_status: LifecycleStatus


@dataclass(frozen=True)
class SamplingAssetContext:
    asset: FormalAsset
    customer_id: UUID | None
    customer_name: str
    site_id: UUID | None
    site_name: str
    site_location: str | None
    equipment_path: tuple[FormalAsset, ...]
    location_kind: str = field(default='SITE', kw_only=True)


@dataclass(frozen=True)
class AssetSearchMatch(SamplingAssetContext):
    match_reason: MatchReason
    linkable_transformers: tuple[FormalAsset, ...]


def _asset(row) -> FormalAsset:
    return FormalAsset(
        id=row['id'],
        system_asset_number=row['system_asset_number'],
        asset_type=AssetType(row['asset_type']),
        serial_number=row['serial_number'],
        model=row['model'],
        material_number=row['material_number'],
        lifecycle_status=LifecycleStatus(row['lifecycle_status']),
    )


@dataclass(frozen=True)
class TransformerIdentity:
    id: UUID
    system_asset_number: str
    serial_number: str
    model: str | None


class TransformerReader(Protocol):
    def transformer_identity(self, actor: ActorContext, asset_id: UUID) -> TransformerIdentity: ...


@dataclass(frozen=True)
class HealthAsset:
    id: UUID
    asset_type: str
    serial_number: str
    system_asset_number: str
    parent_asset_id: UUID | None


class PhysicalTransformerReader(Protocol):
    def lookup_physical_transformer(self, actor: ActorContext, *, asset_id=None,
            system_asset_number=None, connection: Connection | None=None) -> TransformerIdentity: ...
    def resolve_sampling_context(self, actor: ActorContext, asset_id: UUID, *, sampled_at: datetime | date, source_timezone: str | None = None,
            connection: Connection | None=None) -> SamplingAssetContext: ...


class HealthAssetReader(Protocol):
    def health_assets(self, actor: ActorContext, root: UUID, at: datetime) -> tuple[HealthAsset, ...]: ...


class AlarmAssetReader(Protocol):
    def alarm_assets(self, actor: ActorContext, at: datetime) -> tuple[dict, ...]: ...


class AssetDirectory:
    """Read-only official asset queries used by the portal and laboratory module."""

    def alarm_assets(self, actor: ActorContext, at: datetime) -> tuple[dict, ...]:
        require_permission(actor, 'analysis.read')
        if at.tzinfo is None or at.utcoffset() is None:
            raise AssetQueryError('timezone_required')
        from .alarm_context import alarm_contexts
        return alarm_contexts(self._engine, at, AssetQueryError)

    def __init__(
        self,
        engine: Engine,
        *,
        clock: Callable[[], datetime] | None = None,
    ):
        self._engine = engine
        self._clock = clock or (lambda: datetime.now(timezone.utc))

    def lookup_physical_transformer(self, actor: ActorContext, *, asset_id=None,
                                    system_asset_number=None, connection: Connection | None=None) -> TransformerIdentity:
        """Exact immutable physical identity, independent of an installation date."""
        require_permission(actor,'assets.read')
        if asset_id is None and system_asset_number is None:
            raise AssetQueryError('invalid_asset_query')
        if asset_id is not None:
            try: asset_id=UUID(str(asset_id))
            except (ValueError,TypeError,AttributeError):
                raise AssetQueryError('invalid_asset_query') from None
        if system_asset_number is not None and (not isinstance(system_asset_number,str)
                or not 1<=len(system_asset_number)<=80 or not system_asset_number.strip()):
            raise AssetQueryError('invalid_asset_query')
        def read(c):
            rows=c.execute(text("""SELECT id,system_asset_number,serial_number,model,asset_type
                FROM formal_assets WHERE id=:id OR system_asset_number=:number"""),
                dict(id=asset_id,number=system_asset_number)).mappings().all()
            by_id=next((r for r in rows if r['id']==asset_id),None) if asset_id is not None else None
            by_number=next((r for r in rows if r['system_asset_number']==system_asset_number),None) if system_asset_number is not None else None
            if (asset_id is not None and by_id is None) or (system_asset_number is not None and by_number is None):
                raise AssetQueryError('asset_not_found',404)
            if by_id is not None and by_number is not None and by_id['id']!=by_number['id']:
                raise AssetQueryError('asset_identity_conflict',409)
            row=by_id if by_id is not None else by_number
            if row['asset_type']!='TRANSFORMER': raise AssetQueryError('transformer_required')
            return TransformerIdentity(row['id'],row['system_asset_number'],row['serial_number'],row['model'])
        if connection is not None: return read(connection)
        with self._engine.connect() as c: return read(c)

    def material_detail(self, actor: ActorContext, material_number: str) -> dict:
        require_permission(actor,'assets.read')
        if not isinstance(material_number,str) or not 1<=len(material_number)<=120 or not material_number.strip():
            raise AssetQueryError('invalid_material_query',422)
        with self._engine.connect() as c:
            row=c.execute(text('SELECT material_number,model,asset_type FROM asset_materials WHERE material_number=:number'),dict(number=material_number)).mappings().first()
            if row is None: raise AssetQueryError('material_not_found',404)
            return dict(row)

    def import_sources(self, actor: ActorContext, kind: str, target_id, *, page: int = 1) -> dict:
        require_permission(actor,'assets.read')
        directories={'SITE':'sites','CUSTOMER':'customers','ASSET':'formal_assets','MATERIAL':'asset_materials'}
        if kind not in directories or type(page) is not int or not 1<=page<=100000:
            raise AssetQueryError('invalid_source_query',422)
        if kind=='MATERIAL':
            if not isinstance(target_id,str) or not 1<=len(target_id)<=120 or not target_id.strip(): raise AssetQueryError('invalid_source_query',422)
            target_column,identity_column='target_key','material_number'
        else:
            try: target_id=UUID(str(target_id))
            except (ValueError,TypeError,AttributeError) as error: raise AssetQueryError('invalid_source_query',422) from error
            target_column,identity_column='target_id','id'
        with self._engine.connect().execution_options(isolation_level='REPEATABLE READ') as c:
            table=directories[kind]
            if c.execute(text(f'SELECT {identity_column} FROM {table} WHERE {identity_column}=:id'),dict(id=target_id)).scalar() is None:
                raise AssetQueryError('source_target_not_found',404)
            params=dict(kind=kind,id=target_id,offset=(page-1)*20)
            total=c.execute(text(f'SELECT count(*) FROM asset_import_sources WHERE kind=:kind AND {target_column}=:id'),params).scalar_one()
            rows=c.execute(text(f"""SELECT s.*,b.filename,b.format_version,b.mode,u.display_name FROM asset_import_sources s
                JOIN asset_import_batches b ON b.id=s.batch_id JOIN users u ON u.id=s.actor_id
                WHERE s.kind=:kind AND s.{target_column}=:id ORDER BY s.occurred_at DESC,s.id LIMIT 20 OFFSET :offset"""),params).mappings().all()
            return dict(sources=[dict(row) for row in rows],total=total,page=page)

    def export_sites(self, actor: ActorContext) -> 'SiteExportFile':
        """Return a complete readable-site workbook; caller must close its file."""
        require_permission(actor, 'assets.read')
        from .site_export import generate
        exported = None
        try:
            exported = generate(self._engine, self._clock().astimezone(timezone.utc))
            with self._engine.begin() as connection:
                AuditTrail(clock=self._clock).append(connection, actor, SiteExportAction.PREPARED,
                    entity_id=exported.export_id, details={
                        'scope': 'all_readable_sites', 'site_count': exported.site_count,
                        'schema_version': exported.schema_version,
                        'generated_at': exported.generated_at.isoformat(), 'delivery': 'prepared_for_download',
                    })
            return exported
        except Exception as error:
            if exported is not None:
                exported.file.close()
            raise AssetQueryError('site_export_unavailable', 503) from error

    def dashboard(self, actor: ActorContext, **filters) -> dict:
        require_permission(actor, 'assets.read')
        from .dashboard import dashboard
        try:
            query = DashboardQuery(**filters)
        except ValidationError as error:
            raise AssetQueryError('invalid_dashboard_query') from error
        return dashboard(self._engine, query, self._clock())

    def transformer_identity(self, actor: ActorContext, asset_id: UUID) -> TransformerIdentity:
        """Stable physical identity for analysis, independent of current installation."""
        require_permission(actor, 'analysis.read')
        with self._engine.connect() as connection:
            row = connection.execute(text('''SELECT id,system_asset_number,serial_number,model,asset_type
                FROM formal_assets WHERE id=:id'''), {'id': asset_id}).mappings().first()
        if row is None:
            raise AssetQueryError('asset_not_found', 404)
        if row['asset_type'] != 'TRANSFORMER':
            raise AssetQueryError('transformer_required')
        return TransformerIdentity(row['id'], row['system_asset_number'], row['serial_number'], row['model'])

    def health_assets(self, actor: ActorContext, root: UUID, at: datetime) -> tuple[HealthAsset, ...]:
        """Current subtree facts, without analysis policy or inferred health."""
        require_permission(actor, 'analysis.read')
        if at.tzinfo is None or at.utcoffset() is None:
            raise AssetQueryError('timezone_required')
        with self._engine.connect() as c:
            rows = c.execute(text('''WITH RECURSIVE tree AS (
                SELECT a.id,a.asset_type,a.serial_number,a.system_asset_number,NULL::uuid AS parent_asset_id,
                    ARRAY[a.id] AS path,false AS cycle FROM formal_assets a WHERE a.id=:root
                UNION ALL
                SELECT a.id,a.asset_type,a.serial_number,a.system_asset_number,i.parent_asset_id,
                    t.path||a.id,a.id=ANY(t.path) FROM tree t
                JOIN asset_installations i ON i.parent_asset_id=t.id AND i.valid_from<=:at
                    AND (i.valid_to IS NULL OR :at<i.valid_to)
                JOIN formal_assets a ON a.id=i.asset_id WHERE NOT t.cycle
            ), active_counts AS (
                SELECT asset_id,count(*) AS locations FROM asset_installations
                WHERE valid_from<=:at AND (valid_to IS NULL OR :at<valid_to) GROUP BY asset_id
            ) SELECT tree.*,COALESCE(active_counts.locations,0) AS locations FROM tree
              LEFT JOIN active_counts ON active_counts.asset_id=tree.id ORDER BY tree.id'''), dict(root=root,at=at)).mappings().all()
        if not rows:
            raise AssetQueryError('asset_not_found',404)
        if any(r['cycle'] or r['locations']>1 for r in rows) or len({r['id'] for r in rows}) != len(rows):
            raise AssetQueryError('ambiguous_asset_hierarchy',409)
        return tuple(HealthAsset(r['id'],r['asset_type'],r['serial_number'],r['system_asset_number'],r['parent_asset_id']) for r in rows)

    def site_detail(self, actor: ActorContext, site_id: UUID, **filters) -> dict:
        require_permission(actor, 'assets.read')
        from .dashboard import site_detail
        try:
            query = EquipmentQuery(**filters)
        except ValidationError as error:
            raise AssetQueryError('invalid_equipment_query') from error
        result = site_detail(self._engine, site_id, query, self._clock())
        if result is None:
            raise AssetQueryError('site_not_found', 404)
        return result

    def equipment_detail(self, actor: ActorContext, asset_id: UUID) -> dict:
        """Current parent path and direct children; repeat this query to walk the tree."""
        require_permission(actor, 'assets.read')
        at = self._clock()
        with self._engine.connect().execution_options(isolation_level='REPEATABLE READ') as connection:
            from .lifecycle import location_at
            try:
                location = location_at(connection, asset_id, at)
            except AssetQueryError as error:
                if error.status == 404:
                    raise
                raise AssetQueryError('asset_context_unavailable', 409) from error
            columns = ('id,system_asset_number,serial_number,model,material_number,asset_type,'
                       'machine_type,lifecycle_status,power_mw,energy_mwh,product_line,'
                       'equipment_name,tag_number,commissioning_date,battery_manufacturer,'
                       "COALESCE(NULLIF(tag_number,''),NULLIF(equipment_name,''),system_asset_number) AS display_name")
            path = [dict(connection.execute(text(f'SELECT {columns} FROM formal_assets WHERE id=:id'),
                                            {'id': node['id']}).mappings().one())
                    for node in location['path']]
            children = connection.execute(text(f'''SELECT {columns} FROM formal_assets
                WHERE id IN (SELECT asset_id FROM asset_installations
                    WHERE parent_asset_id=:id AND valid_from<=:at
                    AND (valid_to IS NULL OR valid_to>:at))
                ORDER BY system_asset_number,id'''), {'id': asset_id, 'at': at}).mappings().all()
            # Reject ambiguous effective installations instead of showing a misleading tree.
            for child in children:
                try:
                    location_at(connection, child['id'], at)
                except AssetQueryError as error:
                    raise AssetQueryError('asset_context_unavailable', 409) from error
            site = None
            if location['site_id']:
                site = dict(connection.execute(text('''SELECT s.id,s.site_name,c.customer_name,s.location_text
                    FROM sites s JOIN customers c ON c.id=s.customer_id WHERE s.id=:id'''), {'id': location['site_id']}).mappings().one())
            return {'equipment': path[-1], 'path': path,
                    'site': site, 'location': location,
                    'children': [dict(child) for child in children], 'health_status': 'UNASSESSED'}

    def search(
        self,
        actor: ActorContext,
        serial_query: str,
        *,
        effective_at: datetime | None = None,
        limit: int = 20,
    ) -> tuple[AssetSearchMatch, ...]:
        require_permission(actor, 'assets.read')
        query = serial_query.strip()
        if not query or len(query) > 160 or not 1 <= limit <= 50:
            raise AssetQueryError('invalid_asset_search')
        at = effective_at or self._clock()
        if at.tzinfo is None:
            raise AssetQueryError('effective_at_requires_timezone')

        with self._engine.connect() as connection:
            matches = []
            normalized_query = query.lower()
            escaped_query = normalized_query.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
            offset = 0
            batch_size = max(50, limit)
            while len(matches) < limit:
                rows = connection.execute(
                    text(
                        """SELECT * FROM formal_assets
                        WHERE lower(serial_number) LIKE :contains ESCAPE '\\'
                        ORDER BY
                            CASE
                                WHEN lower(serial_number) = :exact THEN 0
                                WHEN lower(serial_number) LIKE :prefix ESCAPE '\\' THEN 1
                                ELSE 2
                            END,
                            serial_number,system_asset_number
                        LIMIT :batch_size OFFSET :offset"""
                    ),
                    {
                        'exact': normalized_query,
                        'prefix': escaped_query + '%',
                        'contains': '%' + escaped_query + '%',
                        'batch_size': batch_size,
                        'offset': offset,
                    },
                ).mappings().all()
                if not rows:
                    break
                offset += len(rows)
                for row in rows:
                    try:
                        context = self._context(connection, row['id'], at)
                    except AssetQueryError:
                        # An asset without an effective path is not linkable to a sample.
                        continue
                    normalized_serial = row['serial_number'].lower()
                    reason = (
                        MatchReason.EXACT_SERIAL
                        if normalized_serial == normalized_query
                        else MatchReason.SERIAL_PREFIX
                        if normalized_serial.startswith(normalized_query)
                        else MatchReason.SERIAL_CONTAINS
                    )
                    children = ()
                    if row['asset_type'] == AssetType.WHOLE_UNIT:
                        children = tuple(
                            _asset(child)
                            for child in connection.execute(
                                text(
                                    """SELECT child.* FROM formal_assets child
                                    JOIN asset_installations installation
                                      ON installation.asset_id=child.id
                                    WHERE installation.parent_asset_id=:parent
                                      AND child.asset_type='TRANSFORMER'
                                      AND installation.valid_from<=:at
                                      AND (installation.valid_to IS NULL OR installation.valid_to>:at)
                                    ORDER BY child.serial_number,child.system_asset_number"""
                                ),
                                {'parent': row['id'], 'at': at},
                            ).mappings()
                        )
                    matches.append(
                        AssetSearchMatch(
                            asset=context.asset,
                            customer_id=context.customer_id,
                            customer_name=context.customer_name,
                            site_id=context.site_id,
                            site_name=context.site_name,
                            site_location=context.site_location,
                            location_kind=context.location_kind,
                            equipment_path=context.equipment_path,
                            match_reason=reason,
                            linkable_transformers=children,
                        )
                    )
                    if len(matches) == limit:
                        break
            return tuple(matches)

    def lock_sampling_context(self, actor: ActorContext, connection: Connection) -> None:
        """Stabilize the asset graph until the caller's transaction completes.

        Call before locking a sample; the asset module owns the graph lock protocol.
        This does not commit, close, or mutate caller business records.
        """
        require_permission(actor, 'assets.read')
        connection.execute(text('SELECT pg_advisory_xact_lock(110011)'))

    def resolve_sampling_context(
        self,
        actor: ActorContext,
        asset_id: UUID,
        *,
        sampled_at: datetime | date, source_timezone: str | None = None,
        connection: Connection | None = None,
    ) -> SamplingAssetContext:
        """Resolve sampling identity; optionally join a caller-owned DB transaction.

        The optional connection is transaction infrastructure, not asset-table access:
        asset traversal/interpretation remains here. Caller retains commit/rollback
        ownership; this method never closes or commits the supplied connection.
        """
        require_permission(actor, 'assets.read')
        if not isinstance(sampled_at, datetime):
            if connection is None:
                with self._engine.connect().execution_options(isolation_level='REPEATABLE READ') as c:
                    return self.resolve_sampling_context(actor, asset_id, sampled_at=sampled_at,
                                                         source_timezone=source_timezone, connection=c)
            start, end = bounds(sampled_at, source_timezone)
            context = self._context(connection, asset_id, start)
            edges = connection.execute(text("""
                SELECT 1 FROM asset_installations WHERE asset_id=ANY(CAST(:path AS uuid[]))
                  AND ((valid_from>:start AND valid_from<=:end) OR (valid_to>:start AND valid_to<=:end))
                LIMIT 1"""), dict(path=[a.id for a in context.equipment_path], start=start, end=end)).first()
            if edges or self._context(connection, asset_id, end) != context:
                raise AssetQueryError('ambiguous_sampling_period', 409)
            return context
        if sampled_at.tzinfo is None:
            raise AssetQueryError('sampled_at_requires_timezone')
        if connection is not None:
            return self._context(connection, asset_id, sampled_at)
        with self._engine.connect() as connection:
            return self._context(connection, asset_id, sampled_at)

    def _context(self, connection, asset_id: UUID, at: datetime) -> SamplingAssetContext:
        from .lifecycle import status_at
        row = connection.execute(
            text('SELECT * FROM formal_assets WHERE id=:id'), {'id': asset_id}
        ).mappings().first()
        if not row:
            raise AssetQueryError('asset_not_found', 404)

        selected = replace(_asset(row), lifecycle_status=LifecycleStatus(status_at(connection, asset_id, at)[0]))
        path = [selected]
        visited = {selected.id}
        current = selected
        for _ in range(20):
            installations = connection.execute(
                text(
                    """SELECT parent_asset_id,site_id,repair_center FROM asset_installations
                    WHERE asset_id=:asset
                      AND valid_from<=:at
                      AND (valid_to IS NULL OR valid_to>:at)
                    ORDER BY valid_from DESC LIMIT 2"""
                ),
                {'asset': current.id, 'at': at},
            ).mappings().all()
            if len(installations) != 1:
                raise AssetQueryError('asset_context_unavailable', 409)
            installation = installations[0]
            if installation['repair_center']:
                if selected.lifecycle_status not in (LifecycleStatus.UNDER_REPAIR, LifecycleStatus.SPARE):
                    raise AssetQueryError('asset_context_unavailable', 409)
                return SamplingAssetContext(asset=selected, customer_id=None, customer_name='',
                    site_id=None, site_name='维修中心', site_location=None,
                    equipment_path=tuple(reversed(path)), location_kind='REPAIR_CENTER')
            if installation['site_id']:
                location = connection.execute(
                    text(
                        """SELECT s.id,s.site_name,s.location_text,
                                  c.id AS customer_id,c.customer_name
                        FROM sites s JOIN customers c ON c.id=s.customer_id
                        WHERE s.id=:site"""
                    ),
                    {'site': installation['site_id']},
                ).mappings().first()
                if not location:
                    raise AssetQueryError('asset_context_unavailable', 409)
                return SamplingAssetContext(
                    asset=selected,
                    customer_id=location['customer_id'],
                    customer_name=location['customer_name'],
                    site_id=location['id'],
                    site_name=location['site_name'],
                    site_location=location['location_text'],
                    equipment_path=tuple(reversed(path)),
                )
            parent = connection.execute(
                text('SELECT * FROM formal_assets WHERE id=:id'),
                {'id': installation['parent_asset_id']},
            ).mappings().first()
            if not parent or parent['id'] in visited:
                raise AssetQueryError('asset_context_unavailable', 409)
            current = replace(_asset(parent), lifecycle_status=LifecycleStatus(status_at(connection, parent['id'], at)[0]))
            visited.add(current.id)
            path.append(current)
        raise AssetQueryError('asset_context_unavailable', 409)


def http_router(directory: AssetDirectory, actor_dependency: Callable, lifecycle, mutation_actor: Callable, site_basics):
    """Compose the asset-owned HTTP adapter without exposing internal imports."""
    from .http import assets_router

    return assets_router(directory, actor_dependency, lifecycle, mutation_actor, site_basics)


from .lifecycle import AssetLifecycle
from .imports import AssetImports
from .site_basics import SiteBasics


def import_http_router(imports: AssetImports, actor_dependency, mutation_actor):
    from .import_http import import_router
    return import_router(imports, actor_dependency, mutation_actor)

from .site_export import SiteExportFile  # noqa: E402
