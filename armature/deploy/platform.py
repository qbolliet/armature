"""Fragment of a platform repository: ``deploy/platform/`` of a project.

A project declares itself to a platform repository (reconciled by ArgoCD) with
one folder, copied without any change into the ``projects/<project>/`` folder
of that repository:

* ``project.yaml`` states what the project is and what it needs: components
  (one published Helm chart each), environments (release names, value files,
  PostgreSQL databases, optional exposure of DuckLake catalogs to a shared
  read API), PostgreSQL roles and the names and keys of the expected secrets;
* ``values/*.yaml`` are the Helm value files cited by ``project.yaml``.

The folder never says *where* the project runs: namespace, domain, bucket,
registries and service addresses belong to the instance file of the platform
repository. A value that differs from one instance to the next is written in
an ``instanceValues`` tree (or an ``api`` block) through a variable of a
closed list (``${s3.bucket}``, ``${image.tag}``…), which the platform replaces
at rendering; anywhere else such a variable would stay literal.

:func:`fragment_errors` checks a folder against the versioned schema of the
contract shipped in this package (``schemas/project.v<N>.schema.json``) and
against the rules the platform only enforces when it renders: closed list of
variables, value files present and cited, databases owned by declared roles,
exposed catalogs on declared databases, unique releases, hosts and databases.
It needs neither Kedro nor DuckLake: a project runs it in its CI.

:func:`update_api_block` writes the exposure block of ``project.yaml``
(``environments.<env>.api.catalogs``) between two marker comments, from
:class:`ApiCatalog` declarations, or checks that it is up to date; a project
declares them with :class:`ApiExposure`, which adds the command
``kedro <namespace> api-fragment [--env <env>] [--check]``. A project that
exposes the catalogs of several environments (a production and an acceptance
environment, each with its own database) gives each environment its own pair
of markers, named after it.
"""
# Importation des modules
from __future__ import annotations
# Modules de base
from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Tuple, Union

# Fichier de déclaration du projet et dossier de ses fichiers de valeurs
PROJECT_FILE = "project.yaml"
VALUES_FOLDER = "values"
# Dossier du fragment dans un projet généré par le template
DEFAULT_FRAGMENT = Path("deploy") / "platform"
# Schéma de chaque version du contrat, livré avec le paquet
SCHEMAS = {1: "project.v1.schema.json"}
_SCHEMA_FOLDER = Path(__file__).resolve().parent / "schemas"

# Variable d'instance : `${…}` dans une chaîne
_VARIABLE = re.compile(r"\$\{([^}]*)\}")
# Services de la plateforme et champs qu'une instance peut renseigner pour chacun
SERVICES = ("postgresql", "mlflow", "argo-workflows", "external-secrets", "api", "portal")
SERVICE_FIELDS = ("address", "secretName", "version", "serviceAccount")
# Liste fermée des variables : la plateforme arrête le rendu sur toute autre
_KNOWN_VARIABLES = (
    re.compile(r"^(project|environment|namespace|domain|host)$"),
    re.compile(r"^ingress\.className$"),
    re.compile(r"^image\.tag$"),
    re.compile(r"^registries\.(images|charts)\.[a-z0-9]([a-z0-9-]*[a-z0-9])?$"),
    re.compile(r"^s3\.(bucket|endpoint|region)$"),
    re.compile(rf"^services\.({'|'.join(map(re.escape, SERVICES))})\.({'|'.join(SERVICE_FIELDS)})$"),
)
# Sections où la plateforme remplace les variables
_SUBSTITUTED = ("instanceValues", "api")

# Marqueurs du bloc d'exposition généré dans project.yaml
API_BLOCK_BEGIN = "# >>> api-fragment"
API_BLOCK_END = "# <<< api-fragment"


# Fonction des marqueurs du bloc d'exposition d'un environnement
def api_block_markers(environment: Optional[str] = None) -> Tuple[str, str]:
    """Return the begin and end marker of the exposure block of an environment.

    Args:
        environment: Environment the block belongs to; ``None`` for the single
            unnamed block of a project that exposes one environment.

    Returns:
        ``(begin, end)``: the begin marker (the rendered line goes on with
        ``" : bloc généré…"``) and the end marker, both without indentation.

    Examples:
        >>> api_block_markers()
        ('# >>> api-fragment', '# <<< api-fragment')
        >>> api_block_markers("demo")
        ('# >>> api-fragment demo', '# <<< api-fragment demo')
    """
    if environment is None:
        return API_BLOCK_BEGIN, API_BLOCK_END
    return f"{API_BLOCK_BEGIN} {environment}", f"{API_BLOCK_END} {environment}"


# Fonction de lecture du schéma d'une version du contrat
def project_schema(version: int = 1) -> Dict[str, Any]:
    """Return the JSON schema of a version of the project contract.

    Args:
        version: ``contractVersion`` of the fragment.

    Returns:
        The schema, as a mapping.

    Raises:
        KeyError: If this version of the contract is unknown to this package.

    Examples:
        >>> project_schema(1)["properties"]["contractVersion"]
        {'description': 'Version du format.', 'const': 1}
    """
    if version not in SCHEMAS:
        raise KeyError(f"contractVersion {version!r} unknown: expected one of {sorted(SCHEMAS)}")
    return json.loads((_SCHEMA_FOLDER / SCHEMAS[version]).read_text(encoding="utf-8"))


# Fonction de test d'une variable d'instance
def known_variable(name: str) -> bool:
    """Tell whether a variable belongs to the closed list of the platform.

    Args:
        name: Variable name, without ``${`` and ``}``.

    Returns:
        ``True`` for a variable the platform replaces.

    Examples:
        >>> known_variable("s3.bucket"), known_variable("services.argo-workflows.version")
        (True, True)
        >>> known_variable("s3.access_key"), known_variable("services.redis.address")
        (False, False)
    """
    return any(pattern.match(name) for pattern in _KNOWN_VARIABLES)


# Générateur des chaînes d'un arbre YAML, avec leur chemin
def _strings(value: Any, path: str) -> Iterator[Tuple[str, str]]:
    """Yield ``(path, text)`` for every string of a YAML tree (keys included)."""
    if isinstance(value, Mapping):
        for key, item in value.items():
            child = f"{path}.{key}" if path else str(key)
            if isinstance(key, str):
                yield child, key
            yield from _strings(item, child)
    elif isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            yield from _strings(item, f"{path}[{index}]")
    elif isinstance(value, str):
        yield path, value


# Fonction de contrôle des variables d'un arbre
def _variable_errors(value: Any, path: str, substituted: bool) -> List[str]:
    """Return the misplaced or unknown ``${…}`` variables of a tree."""
    errors: List[str] = []
    for where, text in _strings(value, path):
        for name in _VARIABLE.findall(text):
            if not substituted:
                errors.append(
                    f"{where}: ${{{name}}} would stay literal (variables are only replaced in "
                    "instanceValues and api)"
                )
            elif not known_variable(name):
                errors.append(f"{where}: unknown variable ${{{name}}}")
    return errors


# Fonction de contrôle des variables de project.yaml
def _project_variable_errors(project: Mapping[str, Any]) -> List[str]:
    """Check every variable of ``project.yaml``: known, and only where it is replaced."""
    errors: List[str] = []
    for key, value in project.items():
        if key == "components" and isinstance(value, Mapping):
            for name, component in value.items():
                errors.extend(_component_variable_errors(component, f"components.{name}"))
        elif key == "environments" and isinstance(value, Mapping):
            for name, environment in value.items():
                errors.extend(_environment_variable_errors(environment, f"environments.{name}"))
        else:
            errors.extend(_variable_errors(value, str(key), substituted=False))
    return errors


# Fonction de contrôle des variables d'un composant ou d'un placement
def _component_variable_errors(component: Any, path: str) -> List[str]:
    """Check the variables of a component (or of its placement in an environment)."""
    if not isinstance(component, Mapping):
        return []
    errors: List[str] = []
    for key, value in component.items():
        errors.extend(_variable_errors(value, f"{path}.{key}", substituted=key in _SUBSTITUTED))
    return errors


# Fonction de contrôle des variables d'un environnement
def _environment_variable_errors(environment: Any, path: str) -> List[str]:
    """Check the variables of an environment (placements, databases, exposure)."""
    if not isinstance(environment, Mapping):
        return []
    errors: List[str] = []
    for key, value in environment.items():
        if key == "components" and isinstance(value, Mapping):
            for name, placement in value.items():
                errors.extend(_component_variable_errors(placement, f"{path}.components.{name}"))
        else:
            errors.extend(_variable_errors(value, f"{path}.{key}", substituted=key in _SUBSTITUTED))
    return errors


# Fonction de relevé des doublons d'une liste de noms
def _duplicates(names: Sequence[Any]) -> List[Any]:
    """Return the names declared more than once, in order of first repetition."""
    seen, repeated = set(), []
    for name in names:
        if name in seen and name not in repeated:
            repeated.append(name)
        seen.add(name)
    return repeated


# Fonction de contrôle des références croisées de project.yaml
def _reference_errors(project: Mapping[str, Any]) -> List[str]:
    """Check what the platform only checks at rendering: owners, databases, uniqueness."""
    errors: List[str] = []
    components = set(project.get("components") or {})
    environments = project.get("environments") or {}
    roles = {role["name"]: role for role in project.get("roles") or []}
    secrets = {secret["name"] for secret in project.get("secrets") or []}
    errors.extend(f"roles: role {name} declared twice" for name in _duplicates(
        [role["name"] for role in project.get("roles") or []]))
    errors.extend(f"secrets: secret {name} declared twice" for name in _duplicates(
        [secret["name"] for secret in project.get("secrets") or []]))
    for secret in project.get("secrets") or []:
        for name in set(secret.get("components") or ()) - components:
            errors.append(f"secrets: {secret['name']} read by an unknown component, {name}")
        for name in set(secret.get("environments") or ()) - set(environments):
            errors.append(f"secrets: {secret['name']} read in an unknown environment, {name}")

    releases: List[str] = []
    hosts: List[str] = []
    databases: List[str] = []
    catalogs: List[str] = []
    for environment_name, environment in environments.items():
        where = f"environments.{environment_name}"
        for component_name, placement in (environment.get("components") or {}).items():
            if component_name not in components:
                errors.append(f"{where}.components: unknown component {component_name}")
            releases.append(placement["release"])
            if placement.get("host"):
                hosts.append(placement["host"])
        declared = []
        for database in environment.get("databases") or []:
            declared.append(database["name"])
            databases.append(database["name"])
            if database["owner"] not in roles:
                errors.append(f"{where}.databases: {database['name']} owned by an undeclared role, {database['owner']}")
            elif roles[database["owner"]].get("access") != "owner":
                errors.append(f"{where}.databases: {database['name']} owned by role {database['owner']}, whose access is not owner")
        for catalog_name, catalog in ((environment.get("api") or {}).get("catalogs") or {}).items():
            catalogs.append(catalog_name)
            if catalog["database"] not in declared:
                errors.append(f"{where}.api.catalogs.{catalog_name}: database {catalog['database']} not declared in this environment")
            secret = (catalog.get("postgres") or {}).get("existingSecret")
            readers = {role.get("passwordSecret") for role in roles.values() if role.get("access") == "read"}
            if secret and secret not in readers | secrets:
                errors.append(
                    f"{where}.api.catalogs.{catalog_name}: secret {secret} is neither the passwordSecret "
                    "of a read role nor a declared secret"
                )
    errors.extend(f"environments: release {name} used twice" for name in _duplicates(releases))
    errors.extend(f"environments: host {name} used twice" for name in _duplicates(hosts))
    errors.extend(f"environments: database {name} declared twice" for name in _duplicates(databases))
    errors.extend(f"environments: catalog {name} exposed twice" for name in _duplicates(catalogs))
    return errors


# Fonction de contrôle des fichiers de valeurs
def _values_errors(directory: Path, project: Mapping[str, Any]) -> List[str]:
    """Check that the cited value files exist, are all cited and hold no variable."""
    import yaml

    errors: List[str] = []
    cited = set()
    for environment_name, environment in (project.get("environments") or {}).items():
        for component_name, placement in (environment.get("components") or {}).items():
            for value_file in placement.get("valueFiles") or []:
                cited.add(value_file)
                if not (directory / value_file).is_file():
                    errors.append(
                        f"environments.{environment_name}.components.{component_name}.valueFiles: "
                        f"{value_file} not found"
                    )
    present = sorted(
        path.relative_to(directory).as_posix()
        for path in directory.rglob("*")
        if path.is_file() and path.suffix in (".yaml", ".yml") and path.name != PROJECT_FILE
    )
    for value_file in present:
        if value_file not in cited:
            errors.append(f"{value_file}: value file cited by no environment")
            continue
        try:
            values = yaml.safe_load((directory / value_file).read_text(encoding="utf-8"))
        except yaml.YAMLError as error:
            errors.append(f"{value_file}: invalid YAML ({error})")
            continue
        errors.extend(f"{value_file}: {message}" for message in _variable_errors(values, "", substituted=False))
    return errors


# Fonction de contrôle d'un fragment
def fragment_errors(directory: Union[str, Path] = DEFAULT_FRAGMENT) -> List[str]:
    """Check a platform fragment: schema of its contract version and rendering rules.

    Args:
        directory: Fragment folder, holding ``project.yaml`` and its value
            files (``deploy/platform`` of a generated project by default).

    Returns:
        One message per error; empty when the folder can be copied as is into
        a platform repository.

    Examples:
        >>> fragment_errors("no/such/folder")
        ['no/such/folder/project.yaml: file not found']
    """
    import jsonschema
    import yaml

    directory = Path(directory)
    path = directory / PROJECT_FILE
    if not path.is_file():
        return [f"{path.as_posix()}: file not found"]
    try:
        project = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        return [f"{PROJECT_FILE}: invalid YAML ({error})"]
    if not isinstance(project, Mapping):
        return [f"{PROJECT_FILE}: a mapping is expected"]
    try:
        schema = project_schema(project.get("contractVersion"))
    except (KeyError, TypeError) as error:
        return [f"{PROJECT_FILE}: {error.args[0] if error.args else error}"]

    # Schéma d'abord : les contrôles suivants supposent les champs bien formés
    validator = jsonschema.Draft7Validator(schema)
    errors = [
        f"{PROJECT_FILE}: {'.'.join(map(str, error.absolute_path)) or '(root)'}: {error.message}"
        for error in sorted(validator.iter_errors(project), key=lambda error: list(map(str, error.absolute_path)))
    ]
    if errors:
        return errors
    errors.extend(f"{PROJECT_FILE}: {message}" for message in _project_variable_errors(project))
    errors.extend(f"{PROJECT_FILE}: {message}" for message in _reference_errors(project))
    errors.extend(_values_errors(directory, project))
    return errors


# Catalogue exposé à l'API de lecture de la plateforme
@dataclass(frozen=True)
class ApiCatalog:
    """A DuckLake catalog exposed to the shared read API of a platform.

    Attributes:
        name: Catalog name in the API (lower case letters, digits and ``_``).
        database: PostgreSQL database of the catalog metadata, declared in
            the same environment.
        data_path: Prefix of the data files under the bucket of the instance
            (``project/datasets/serving/``): the bucket itself arrives at
            rendering, through ``${s3.bucket}``.
        schemas: Exposed schemas; empty to let the API discover them.
        secret: Secret of the read-only role the API connects with.
        user_key: Key of the user name in ``secret``.
        password_key: Key of the password in ``secret``.

    Examples:
        >>> catalog = ApiCatalog("example_serving", "example_serving", "example/serving/",
        ...                      ("scores",), "example-reader-password")
        >>> catalog.declaration()["dataPath"]
        's3://${s3.bucket}/example/serving/'
    """

    name: str
    database: str
    data_path: str
    schemas: Sequence[str]
    secret: str
    user_key: str = "username"
    password_key: str = "password"

    # Méthode de déclaration du catalogue (bloc `api.catalogs.<nom>`)
    def declaration(self) -> Dict[str, Any]:
        """Return the declaration of the catalog in ``project.yaml``.

        Returns:
            ``database``, ``dataPath``, ``schemas`` (when given) and
            ``postgres`` (``existingSecret``, ``userKey``, ``passwordKey``).
        """
        declaration: Dict[str, Any] = {
            "database": self.database,
            "dataPath": f"s3://${{s3.bucket}}/{self.data_path.strip('/')}/",
        }
        if self.schemas:
            declaration["schemas"] = list(self.schemas)
        declaration["postgres"] = {
            "existingSecret": self.secret,
            "userKey": self.user_key,
            "passwordKey": self.password_key,
        }
        return declaration


# Fonction de rendu du bloc d'exposition
def render_api_block(catalogs: Sequence[ApiCatalog], indent: str = "", environment: Optional[str] = None) -> str:
    """Render the ``api`` block of an environment, between its two markers.

    Args:
        catalogs: Exposed catalogs, in order.
        indent: Indentation of the block (that of the environment keys).
        environment: Environment named in the markers; ``None`` for the
            unnamed markers of a project that exposes a single environment.

    Returns:
        The block, markers included, one line per item, ending with a newline.

    Raises:
        ValueError: If no catalog is given or a name is declared twice.

    Examples:
        >>> print(render_api_block([ApiCatalog("c", "c", "p/", (), "s")]), end="")
        # >>> api-fragment : bloc généré, à ne pas modifier à la main
        api:
          catalogs:
            c:
              database: c
              dataPath: s3://${s3.bucket}/p/
              postgres:
                existingSecret: s
                userKey: username
                passwordKey: password
        # <<< api-fragment
    """
    import yaml

    if not catalogs:
        raise ValueError("At least one catalog is expected")
    repeated = _duplicates([catalog.name for catalog in catalogs])
    if repeated:
        raise ValueError(f"Catalogs declared twice: {repeated}")
    body = yaml.safe_dump(
        {"api": {"catalogs": {catalog.name: catalog.declaration() for catalog in catalogs}}},
        sort_keys=False, allow_unicode=True, default_flow_style=False, width=1000,
    )
    begin, end = api_block_markers(environment)
    lines = [f"{begin} : bloc généré, à ne pas modifier à la main", *body.splitlines(), end]
    return "".join(f"{indent}{line}\n" for line in lines)


# Fonction de mise à jour du bloc d'exposition de project.yaml
def update_api_block(
    path: Union[str, Path],
    catalogs: Sequence[ApiCatalog],
    *,
    check: bool = False,
    environment: Optional[str] = None,
) -> bool:
    """Write the exposure block of ``project.yaml``, or check that it is up to date.

    The block is the text between the begin marker line and the end marker
    line (:func:`api_block_markers`); it is rendered at the indentation of the
    begin marker. The rest of the file is kept byte for byte.

    Args:
        path: ``project.yaml`` of the fragment.
        catalogs: Exposed catalogs (see :func:`render_api_block`).
        check: Only compare, without writing.
        environment: Environment whose markers delimit the block; ``None``
            for the unnamed markers (``# >>> api-fragment``).

    Returns:
        ``True`` when the file differs from the rendered block (written,
        unless ``check``), ``False`` when it is up to date.

    Raises:
        FileNotFoundError: If the file does not exist.
        ValueError: If the markers are missing, repeated or out of order.
    """
    path = Path(path)
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines(keepends=True)
    begin_marker, end_marker = api_block_markers(environment)
    # Un marqueur nommé ne se confond pas avec le marqueur sans nom, ni avec celui d'un autre
    # environnement : la ligne est le marqueur seul, ou suivie de « : » et d'un commentaire
    begin_line = re.compile(rf"^{re.escape(begin_marker)}(?: :.*)?$")
    begins = [index for index, line in enumerate(lines) if begin_line.match(line.strip())]
    ends = [index for index, line in enumerate(lines) if line.strip() == end_marker]
    if len(begins) != 1 or len(ends) != 1 or ends[0] < begins[0]:
        raise ValueError(
            f"{path}: one line '{begin_marker}' followed by one line '{end_marker}' is expected"
        )
    begin, end = begins[0], ends[0]
    indent = lines[begin][: len(lines[begin]) - len(lines[begin].lstrip())]
    rendered = "".join(lines[:begin]) + render_api_block(catalogs, indent, environment) + "".join(lines[end + 1:])
    if rendered == text:
        return False
    if not check:
        # Fins de ligne LF : même fichier sous Windows et sous Linux
        path.write_text(rendered, encoding="utf-8", newline="\n")
    return True


# Exposition des catalogues d'un projet, déclarée à `make_cli`
@dataclass(frozen=True)
class ApiExposure:
    """What ``kedro <namespace> api-fragment`` writes into the fragment of a project.

    A project that exposes one environment keeps the unnamed markers of
    ``project.yaml``. A project that exposes several (each with its own
    database, hence its own catalog) lists them in ``environments``: each one
    has a block between markers named after it (``# >>> api-fragment demo``),
    written from the parameters of that environment.

    Attributes:
        catalogs: Parameters of the environment → exposed catalogs; the
            project derives them from its serving parameters.
        fragment: ``project.yaml`` of the fragment, relative to the project.
        environment: Kedro environment whose parameters are read when
            ``environments`` is empty (that of the deployment).
        environments: Kedro environments whose catalogs are exposed, one named
            block each; empty for the single unnamed block of ``environment``.

    Examples:
        >>> exposure = ApiExposure(lambda parameters: [])
        >>> exposure.fragment.as_posix(), exposure.environment, exposure.targets
        ('deploy/platform/project.yaml', 'cloud', (('cloud', None),))
        >>> ApiExposure(lambda parameters: [], environments=("cloud", "demo")).targets
        (('cloud', 'cloud'), ('demo', 'demo'))
    """

    catalogs: Callable[[Mapping[str, Any]], Sequence[ApiCatalog]]
    fragment: Path = DEFAULT_FRAGMENT / PROJECT_FILE
    environment: str = "cloud"
    environments: Sequence[str] = ()

    # Propriété : environnements écrits et nom de leurs marqueurs
    @property
    def targets(self) -> Tuple[Tuple[str, Optional[str]], ...]:
        """Return ``(Kedro environment, marker name)`` of every block written.

        The marker name is ``None`` for the single unnamed block.
        """
        if not self.environments:
            return ((self.environment, None),)
        return tuple((name, name) for name in self.environments)
