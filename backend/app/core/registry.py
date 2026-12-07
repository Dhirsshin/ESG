"""Dynamic agent registry: decorator registration + sync to the `agents` table."""
from .. import db

REGISTRY: dict[str, type] = {}


def register(cls):
    REGISTRY[cls.name] = cls
    return cls


def get(name: str):
    if name not in REGISTRY:
        raise KeyError(f"Agent '{name}' is not registered")
    return REGISTRY[name]()


def sync_to_db():
    for name, cls in REGISTRY.items():
        existing = db.query_one("SELECT name FROM agents WHERE name=?", (name,))
        vals = (cls.description, db.dumps(cls.input_schema.model_json_schema()),
                db.dumps(cls.output_schema.model_json_schema()), db.dumps(cls.tools), cls.version)
        if existing:
            db.execute("UPDATE agents SET description=?,input_schema=?,output_schema=?,tools=?,version=? WHERE name=?",
                       vals + (name,))
        else:
            db.execute("INSERT INTO agents(description,input_schema,output_schema,tools,version,name,status) "
                       "VALUES(?,?,?,?,?,?, 'idle')", vals + (name,))
