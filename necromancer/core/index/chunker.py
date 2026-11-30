"""Line-based chunking. Works for any language and keeps exact line numbers."""

from pydantic import BaseModel

DEFAULT_CHUNK_LINES = 60
DEFAULT_OVERLAP_LINES = 10


class Chunk(BaseModel):
    id: str  # f"{path}:{start_line}"
    path: str  # relative to the repository root, forward slashes
    start_line: int  # 1-based, inclusive
    end_line: int  # 1-based, inclusive
    text: str

    def embedding_text(self) -> str:
        """What gets embedded: the path helps match questions like "the CLI entry point"."""
        return f"{self.path}\n{self.text}"


def chunk_file(
    path: str,
    text: str,
    size: int = DEFAULT_CHUNK_LINES,
    overlap: int = DEFAULT_OVERLAP_LINES,
) -> list[Chunk]:
    """Split `text` into windows of `size` lines, each overlapping the previous by `overlap`.

    Windows that contain only whitespace are dropped, so empty files give no chunks.
    """
    if size < 1:
        raise ValueError("size must be at least 1")
    if not 0 <= overlap < size:
        raise ValueError("overlap must be at least 0 and less than size")
    lines = text.splitlines()
    step = size - overlap
    chunks: list[Chunk] = []
    for start in range(0, len(lines), step):
        end = min(start + size, len(lines))
        body = "\n".join(lines[start:end])
        if body.strip():
            chunks.append(
                Chunk(
                    id=f"{path}:{start + 1}",
                    path=path,
                    start_line=start + 1,
                    end_line=end,
                    text=body,
                )
            )
        if end == len(lines):
            break
    return chunks
