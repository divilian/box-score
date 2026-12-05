from unittest.mock import call

import pytest

import init_db


@pytest.mark.parametrize("existing", [[], ["boxers"], ["boxers", "fights"]])
def test_configure_collections_and_indexes(mongo, monkeypatch, existing):
    mongo.list_collection_names.return_value = existing
    monkeypatch.setenv("MONGO_URI", "mongodb://unit.invalid")
    init_db.main()
    init_db.MongoClient.assert_called_once_with("mongodb://unit.invalid")
    client = init_db.MongoClient.return_value.__enter__.return_value
    assert client.__getitem__.call_args == call("boxing")
    creates = []
    modifications = []
    for name, schema in [("boxers", init_db.BOXER_SCHEMA), ("fights", init_db.FIGHT_SCHEMA)]:
        options = dict(validator={"$jsonSchema": schema}, validationLevel="strict",
                       validationAction="error")
        if name in existing:
            modifications.append(call("collMod", name, **options))
        else:
            creates.append(call(name, **options))
    assert mongo.create_collection.call_args_list == creates
    assert mongo.command.call_args_list == modifications
    assert mongo.boxers.create_index.call_args_list == [
        call("slug", unique=True), call("weight_classes")]
    assert mongo.fights.create_index.call_args_list == [
        call("key", unique=True), call([("participants.boxer_slug", 1), ("date", 1)])]
    mongo.drop_collection.assert_not_called()


def test_source_properties_have_field_schemas():
    for field, schema in init_db.SOURCE["properties"].items():
        assert isinstance(schema, dict), f"sources[].{field} needs a field schema"
