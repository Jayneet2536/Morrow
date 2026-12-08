from uuid import UUID

from fastapi import HTTPException


CONSTRAINTS = (
    "CREATE CONSTRAINT user_id IF NOT EXISTS FOR (u:User) REQUIRE u.id IS UNIQUE",
    "CREATE CONSTRAINT friend_pair_key IF NOT EXISTS FOR (p:FriendPair) REQUIRE p.key IS UNIQUE",
    "CREATE CONSTRAINT relationship_event_id IF NOT EXISTS FOR (e:RelationshipEvent) REQUIRE e.id IS UNIQUE",
    "CREATE INDEX relationship_event_order IF NOT EXISTS FOR (e:RelationshipEvent) ON (e.created_at)",
)


class Graph:
    def __init__(self, driver, database: str):
        self.driver = driver
        self.database = database

    def read(self, query, **params):
        records, _, _ = self.driver.execute_query(query, parameters_=params, database_=self.database, routing_="r")
        return [record.data() for record in records]

    def write(self, function, *args):
        with self.driver.session(database=self.database) as session:
            return session.execute_write(function, *args)

    def initialize(self):
        with self.driver.session(database=self.database) as session:
            for constraint in CONSTRAINTS:
                session.run(constraint).consume()

    def accepted_friends(self, user_id, after=None, limit=None):
        return self.read("""
            MATCH (:User {id: $id})-[r:FRIENDS_WITH]-(other:User)
            WHERE $after IS NULL OR other.id > $after
            RETURN other.id AS id, toString(r.created_at) AS created_at
            ORDER BY id
            """ + (" LIMIT $limit" if limit is not None else ""),
            id=str(user_id), after=str(after) if after else None, limit=limit)

    def requests(self, user_id, incoming, after, limit):
        edge = "(me)<-[r:FRIEND_REQUEST]-(other:User)" if incoming else "(me)-[r:FRIEND_REQUEST]->(other:User)"
        return self.read("""
            MATCH (me:User {id: $id})
            MATCH """ + edge + """
            WHERE $after IS NULL OR other.id > $after
            RETURN other.id AS id, toString(r.created_at) AS created_at
            ORDER BY id LIMIT $limit
            """, id=str(user_id), after=str(after) if after else None, limit=limit)

    def statuses(self, user_id, others):
        rows = self.read("""
            MATCH (me:User {id: $id}), (other:User)
            WHERE other.id IN $others
            RETURN other.id AS id, CASE
                WHEN EXISTS { MATCH (me)-[:FRIENDS_WITH]-(other) } THEN 'friends'
                WHEN EXISTS { MATCH (me)-[:FRIEND_REQUEST]->(other) } THEN 'sent'
                WHEN EXISTS { MATCH (me)<-[:FRIEND_REQUEST]-(other) } THEN 'received'
                ELSE 'none' END AS status
            """, id=str(user_id), others=[str(other) for other in others])
        return {row["id"]: row["status"] for row in rows}

    def incoming_count(self, user_id):
        return self.read("""
            MATCH (:User {id: $id})<-[r:FRIEND_REQUEST]-(:User) RETURN count(r) AS count
            """, id=str(user_id))[0]["count"]

    def change(self, user_id: UUID, other_id: UUID, action: str):
        if user_id == other_id:
            raise HTTPException(400, "Choose another user")
        user, other = str(user_id), str(other_id)
        low, high = sorted((user, other))
        return self.write(change_pair, action, {"user": user, "other": other,
                                                "low": low, "high": high, "key": f"{low}:{high}"})


def change_pair(tx, action, params):
    if action == "send":
        tx.run("""
            MERGE (:User {id: $low})
            MERGE (:User {id: $high})
            MERGE (:FriendPair {key: $key})
            """, params).consume()

    # A write to the unique pair node serializes requests in either direction,
    # acceptance and removal before any relationships are inspected or changed.
    locked = tx.run("""
        MATCH (pair:FriendPair {key: $key})
        SET pair.revision = coalesce(pair.revision, 0) + 1
        RETURN pair.key
        """, params).single()
    if locked is None:
        raise HTTPException(404, "No matching friendship or request")

    pair = "MATCH (me:User {id: $user}), (other:User {id: $other}) "
    if action == "send":
        state = tx.run(pair + """
            RETURN EXISTS { MATCH (me)-[:FRIENDS_WITH]-(other) } AS friends,
                   EXISTS { MATCH (me)<-[:FRIEND_REQUEST]-(other) } AS incoming,
                   EXISTS { MATCH (me)-[:FRIEND_REQUEST]->(other) } AS outgoing
            """, params).single(strict=True)
        if state["friends"]:
            raise HTTPException(409, "You are already friends")
        if state["incoming"]:
            raise HTTPException(409, "This user already sent you a request")
        if not state["outgoing"]:
            tx.run(pair + "CREATE (me)-[:FRIEND_REQUEST {created_at: datetime()}]->(other)", params).consume()
        return

    patterns = {
        "accept": "(me)<-[r:FRIEND_REQUEST]-(other)",
        "ignore": "(me)<-[r:FRIEND_REQUEST]-(other)",
        "cancel": "(me)-[r:FRIEND_REQUEST]->(other)",
        "remove": "(me)-[r:FRIENDS_WITH]-(other)",
    }
    deleted = tx.run(pair + f"MATCH {patterns[action]} DELETE r RETURN count(*) AS count", params).single(strict=True)
    if not deleted["count"]:
        raise HTTPException(404, "No matching friendship or request")

    if action == "accept":
        tx.run("""
            MATCH (first:User {id: $low}), (second:User {id: $high})
            CREATE (first)-[:FRIENDS_WITH {created_at: datetime()}]->(second)
            """, params).consume()
    if action in ("accept", "remove"):
        tx.run("""
            CREATE (:RelationshipEvent {id: randomUUID(), first_id: $low, second_id: $high, created_at: datetime()})
            """, params).consume()
