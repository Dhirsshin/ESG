# ESG Sustainability Intelligence Platform
(work in progress - full README is written in the final phase)

## Run locally
```bash
cd backend
pip install -r requirements.txt
cp ../.env.example ../.env     # add your API key
python -m pytest -q            # run tests
uvicorn app.main:app --reload  # API at http://localhost:8000/docs
```
