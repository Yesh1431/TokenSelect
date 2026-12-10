"""Model registry routes."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..connectors import ConnectorFactory, EndpointConfigError, GenericHTTPConnector
from ..storage import get_db, repository
from .schemas import ModelConfig, TestModelRequest

router = APIRouter(prefix='/models', tags=['models'])


def _validate(config: dict) -> None:
    if config.get('endpoint_url'):
        try:
            GenericHTTPConnector(config)
        except EndpointConfigError as exc:
            raise HTTPException(status_code=422, detail=str(exc))


@router.get('')
def list_models(session: Session = Depends(get_db)):
    return {'models': [repository.model_to_dict(m) for m in repository.list_models(session)]}


@router.post('', status_code=201)
def register_model(model: ModelConfig, session: Session = Depends(get_db)):
    config = model.model_dump()
    _validate(config)
    try:
        repository.create_model(session, config)
    except repository.ModelAlreadyExists:
        raise HTTPException(status_code=409, detail=f"Model already registered: {model.model_id}")
    return {'message': 'Model registered', 'model_id': model.model_id}


@router.put('/{model_id}')
def update_model(model_id: str, model: ModelConfig, session: Session = Depends(get_db)):
    if model.model_id != model_id:
        raise HTTPException(status_code=400, detail='model_id in body must match the URL')
    config = model.model_dump()
    _validate(config)
    repository.upsert_model(session, config)
    return {'message': 'Model updated', 'model_id': model_id}


@router.post('/{model_id}/test')
async def test_model(model_id: str, body: TestModelRequest = TestModelRequest(),
                     session: Session = Depends(get_db)):
    """Send one prompt to the model and return the normalized response (nothing is stored)."""
    model = repository.get_model(session, model_id)
    if model is None:
        raise HTTPException(status_code=404, detail='Model not found')
    if not model.active_flag:  # frontier models are specs only (invariant 8)
        raise HTTPException(status_code=400, detail='Model is inactive and is never called')
    config = repository.model_to_dict(model)
    try:
        connector = ConnectorFactory.for_model(config)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    response = await connector.generate(prompt=body.prompt_text, model=config['model_name'], max_tokens=64)
    return response.to_dict()
