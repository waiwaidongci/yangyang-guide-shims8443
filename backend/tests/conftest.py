import os
import tempfile

import pytest

# 在导入任何 src 模块之前把数据库指到临时 SQLite，避免触碰真实库。
_tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
_tmp.close()
os.environ['DATABASE_URL'] = f'sqlite:///{_tmp.name}'
os.environ['SEED_DEMO'] = 'false'

from migrations.bootstrap import bootstrap  # noqa: E402
from src.config.database import Session  # noqa: E402
from src.constants.workflow import Role  # noqa: E402
from src.domain.fixtures import demo_rows  # noqa: E402
from src.models.account import Account  # noqa: E402
from src.services.catalog import add_dataset  # noqa: E402
from src.utils.security import hash_password  # noqa: E402


@pytest.fixture(scope='session', autouse=True)
def schema():
    bootstrap()


@pytest.fixture()
def session():
    # 服务函数内部会自行 commit，这里只提供普通会话，结束时回滚并关闭。
    db = Session()
    try:
        yield db
    finally:
        db.rollback()
        db.close()


@pytest.fixture()
def accounts(session):
    # 共享库下幂等获取账号，避免唯一邮箱冲突。
    from sqlalchemy import select

    users = {}
    for role in Role:
        email = f'{role.value}-test@demo.local'
        account = session.scalar(select(Account).where(Account.email == email))
        if account is None:
            account = Account(email=email, role=role, password_hash=hash_password('Demo-2611!'))
            session.add(account)
            session.flush()
        users[role.value] = account
    return users


@pytest.fixture()
def dataset(session, accounts):
    return add_dataset(session, f'demo-{os.urandom(4).hex()}', demo_rows(), accounts['analyst'].id)
