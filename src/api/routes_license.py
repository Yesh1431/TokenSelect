"""License status for the dashboard and API clients."""

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import licensing
from ..storage import Model, get_db

router = APIRouter(tags=['license'])


@router.get('/license')
def license_status(session: Session = Depends(get_db)):
    status = licensing.current().to_dict()
    status['usage'] = {'active_models': session.query(Model).filter(Model.active_flag.is_(True)).count()}
    return status
