"""JSON storage of the freshness registries, on the local filesystem or on S3.

The fragments of a registry are small JSON documents, read and written whole:
:class:`JsonLoader` and :class:`JsonSaver` cover exactly that need, on a local
path or, when a bucket is given, on an S3 key (``boto3``). A local write goes
through a temporary file renamed over its target, and an S3 write is a single
PUT: a crash never leaves a half-written fragment in either case.

The format is a contract: the registries of a pipeline in production are read
back by later versions of this module, so the text it writes (indentation, key
order, non-ASCII characters) and the file names :func:`sanitize_shard` derives
must never change.

S3 connection: each argument that is not given is read from the environment
(:data:`S3_ENVIRONMENT`). All four variables are then mandatory, an empty
``AWS_SESSION_TOKEN`` standing for permanent keys.
"""
# Importation des modules
from __future__ import annotations
# Modules de base
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Dict, Optional, Union

# Fragment recevant les valeurs dont il ne reste aucun caractère admis
DEFAULT_SHARD = "_default"
# Caractères interdits dans un nom de fragment (remplacés par « _ »)
_SHARD_FORBIDDEN = re.compile(r"[^A-Za-z0-9_.\-]")

# Arguments de connexion S3 et variable d'environnement lue quand ils sont absents
S3_ENVIRONMENT: Dict[str, str] = {
    "endpoint_url": "AWS_S3_ENDPOINT",
    "aws_access_key_id": "AWS_ACCESS_KEY_ID",
    "aws_secret_access_key": "AWS_SECRET_ACCESS_KEY",
    "aws_session_token": "AWS_SESSION_TOKEN",
}

# Bucket des données d'un projet, posé dans les pods au déploiement : l'image ne connaît ni
# bucket ni point d'accès, la configuration les lit dans l'environnement
S3_BUCKET_VARIABLE = "S3_BUCKET"

# Chemin d'un document : chemin local ou clé S3
StoragePath = Union[str, Path]


# Fonction de normalisation d'un nom de fragment
def sanitize_shard(name: Any) -> str:
    """Turn a shard key into a safe file name (without extension).

    Characters other than letters, digits, ``_``, ``.`` and ``-`` become
    ``_``; leading dots are stripped (dot-files are ignored when listing); an
    empty result falls back to :data:`DEFAULT_SHARD`.

    Args:
        name: Shard key (converted to text).

    Returns:
        Sanitised shard name.

    Examples:
        >>> sanitize_shard("north east@2017")
        'north_east_2017'
        >>> sanitize_shard("")
        '_default'
    """
    sanitized = _SHARD_FORBIDDEN.sub("_", str(name)).lstrip(".")
    return sanitized or DEFAULT_SHARD


# Fonction de vérification de l'extension d'un document
def _check_extension(extension: str) -> None:
    """Raise unless the extension (without its dot) is ``json``.

    Args:
        extension: Extension of the path or key.

    Raises:
        ValueError: If the extension is not ``json``.
    """
    if extension.lower() != "json":
        raise ValueError(f"Unsupported extension '.{extension.lower()}': only '.json' files are supported.")


# Fonction de la clé S3 d'un document
def _object_key(filepath: StoragePath) -> str:
    """Return the S3 key of a document (POSIX separators), once its extension is checked.

    Args:
        filepath: Key, possibly built as a ``Path`` on Windows.

    Returns:
        The object key.

    Raises:
        ValueError: If the key does not end in ``.json``.
    """
    key = Path(filepath).as_posix()
    _check_extension(key.rsplit(".", 1)[-1])
    return key


# Connexion S3 commune au chargement et à la sauvegarde
class S3Storage:
    """Lazy S3 connection shared by :class:`JsonLoader` and :class:`JsonSaver`.

    No connection is opened by the constructor: the attribute ``s3`` (the
    ``boto3`` client) only exists once :meth:`connect` was called, explicitly
    or by the first read or write on a bucket.

    Attributes:
        s3: The ``boto3`` S3 client, absent before the connection.
        s3_package: Name of the S3 library behind ``s3`` (always ``"boto3"``),
            read by the registry to list the objects of a bucket.

    Examples:
        >>> hasattr(S3Storage(), "s3")
        False
    """

    s3_package: str = "boto3"
    s3: Any

    # Méthode de connexion à S3
    def connect(self, *, verify: Optional[bool] = False, **connection: Any) -> "S3Storage":
        """Open the S3 client.

        Args:
            verify: Whether the TLS certificate of the endpoint is checked.
                Off by default: the object storages of a private cluster
                commonly present a certificate signed by an internal authority.
            **connection: ``endpoint_url``, ``aws_access_key_id``,
                ``aws_secret_access_key`` and ``aws_session_token``, read from
                the environment when missing or ``None``
                (:data:`S3_ENVIRONMENT`; ``https://`` is added to the endpoint
                of the environment); any other argument is passed to
                ``boto3.client``.

        Returns:
            The object itself, connected.

        Raises:
            KeyError: If an argument is missing and its variable is not set.
        """
        # Import à la connexion : un registre local ne charge jamais boto3
        from boto3 import client
        from urllib3 import disable_warnings

        # Certificat non vérifié par défaut : un avertissement par requête noierait les journaux
        disable_warnings()
        for argument, variable in S3_ENVIRONMENT.items():
            if connection.get(argument) is None:
                value = os.environ[variable]
                connection[argument] = f"https://{value}" if argument == "endpoint_url" else value
        self.s3 = client("s3", verify=verify, **connection)
        return self

    # Méthode de connexion au premier usage
    def _ensure_connected(self, connection: Dict[str, Any]) -> None:
        """Connect unless already done (the arguments of the first call are kept)."""
        if not hasattr(self, "s3"):
            self.connect(**connection)


# Chargement d'un document JSON
class JsonLoader(S3Storage):
    """Loader of JSON documents, from S3 when a bucket is given, else from a local path.

    Examples:
        >>> JsonLoader().load("absent/registry.json", missing_ok=True) is None
        True
    """

    # Méthode de chargement
    def load(
        self,
        filepath: StoragePath,
        bucket: Optional[str] = None,
        missing_ok: bool = False,
        **connection: Any,
    ) -> Any:
        """Load a JSON document.

        Args:
            filepath: Local path or S3 key.
            bucket: S3 bucket; ``None`` reads the local filesystem.
            missing_ok: Whether an absent document yields ``None`` instead of
                raising. On S3, any error answered by the server counts as an
                absence, a denied access included.
            **connection: Arguments of :meth:`S3Storage.connect`, used by the
                first access to a bucket and ignored for a local path.

        Returns:
            The deserialised document, ``None`` when absent and ``missing_ok``.

        Raises:
            ValueError: If the extension is not ``.json``.
            FileNotFoundError: If the local file is absent, without ``missing_ok``.
            botocore.exceptions.ClientError: If S3 refuses the read, without
                ``missing_ok``.
        """
        # Cas du stockage local
        if bucket is None:
            path = Path(filepath)
            if missing_ok and not path.exists():
                return None
            _check_extension(path.suffix[1:])
            with open(path, encoding="utf-8") as file:
                return json.load(file)
        # Cas de S3
        from botocore.exceptions import ClientError

        self._ensure_connected(connection)
        key = _object_key(filepath)
        try:
            return json.load(self.s3.get_object(Bucket=bucket, Key=key)["Body"])
        except ClientError:
            if missing_ok:
                return None
            raise


# Sauvegarde d'un document JSON
class JsonSaver(S3Storage):
    """Saver of JSON documents, to S3 when a bucket is given, else to a local path.

    Examples:
        >>> import tempfile
        >>> path = Path(tempfile.mkdtemp()) / "state" / "registry.json"
        >>> JsonSaver().save(path, {"a": 1})
        >>> JsonLoader().load(path)
        {'a': 1}
    """

    # Méthode de sauvegarde
    def save(
        self,
        filepath: StoragePath,
        obj: Any,
        bucket: Optional[str] = None,
        *,
        indent: Optional[int] = None,
        ensure_ascii: bool = True,
        **connection: Any,
    ) -> None:
        """Save a JSON document, in one piece.

        Args:
            filepath: Local path (parent directories are created) or S3 key.
            obj: JSON-serialisable object.
            bucket: S3 bucket; ``None`` writes to the local filesystem.
            indent: Indentation of the text.
            ensure_ascii: Whether non-ASCII characters are escaped.
            **connection: Arguments of :meth:`S3Storage.connect`, used by the
                first access to a bucket and ignored for a local path.

        Raises:
            ValueError: If the extension is not ``.json``.
            TypeError: If ``obj`` is not JSON-serialisable.
            OSError: If the local file cannot be written.
            botocore.exceptions.ClientError: If S3 refuses the write.
        """
        # Cas de S3 : un PUT est atomique
        if bucket is not None:
            self._ensure_connected(connection)
            key = _object_key(filepath)
            self.s3.put_object(Bucket=bucket, Key=key, Body=json.dumps(obj, indent=indent, ensure_ascii=ensure_ascii))
            return
        # Cas du stockage local : fichier temporaire du même dossier, puis renommage. Le point
        # initial le masque à la liste des fragments s'il survit à un arrêt brutal
        path = Path(filepath)
        _check_extension(path.suffix[1:])
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, temporary = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-", suffix=path.suffix)
        try:
            with open(descriptor, "w", encoding="utf-8") as file:
                json.dump(obj, file, indent=indent, ensure_ascii=ensure_ascii)
            os.replace(temporary, path)
        except Exception:
            # Nettoyage du fichier temporaire en cas d'échec
            if os.path.exists(temporary):
                os.remove(temporary)
            raise
