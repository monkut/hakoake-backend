from enum import Enum

MAX_S3_BUCKET_LENGTH = 63
MAX_S3_KEY_LENGTH = 1024


class IntegerEnumWithChoices(int, Enum):
    @classmethod
    def choices(cls) -> tuple[tuple[int, str], ...]:
        return tuple((e.value, str(e.value)) for e in cls)

    @classmethod
    def values(cls) -> tuple:
        return tuple(e.value for e in cls)


class StringEnumWithChoices(str, Enum):  # noqa: UP042 (StrEnum changes str() output)
    @classmethod
    def choices(cls) -> tuple[tuple[str, str], ...]:
        return tuple((str(e.value), str(e.value)) for e in cls)

    @classmethod
    def values(cls) -> tuple:
        return tuple(e.value for e in cls)
