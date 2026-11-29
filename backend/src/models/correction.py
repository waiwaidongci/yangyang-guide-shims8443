from sqlalchemy import ForeignKey, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.config.database import Base


class SiteCorrection(Base):
    """工地编号串联更正。原始台账行不改写，只追加这里的串联关系。"""

    __tablename__ = 'site_corrections'

    id: Mapped[int] = mapped_column(primary_key=True)
    dataset_id: Mapped[int] = mapped_column(ForeignKey('datasets.id'), index=True)
    # 两个编号按字典序规整后落库，配合唯一约束防止重复串联。
    site_a: Mapped[str] = mapped_column(String(80))
    site_b: Mapped[str] = mapped_column(String(80))
    reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(16), index=True)  # active / revoked
    created_by: Mapped[int] = mapped_column(ForeignKey('accounts.id'))
    created_at: Mapped[str] = mapped_column(String(32))
    revoked_at: Mapped[str | None] = mapped_column(String(32), nullable=True)
    revoked_by: Mapped[int | None] = mapped_column(ForeignKey('accounts.id'), nullable=True)
    revoke_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
