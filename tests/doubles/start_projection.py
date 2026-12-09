"""Double d'une projection de départ en retard sur les présences déjà admises."""

from service.engine import Engine


class LaggingStartProjection:
    """Retient la connexion d'un camp sans remplacer les décisions du coordinateur.

    Les joueurs entrent toujours par FakeMod. Seule leur projection est désynchronisée,
    sous le verrou du moteur qui appelle `_project_start`, pour éprouver la garde défensive.
    """

    def __init__(self, engine: Engine, side: str) -> None:
        self.engine = engine
        self.side = side
        self.project = engine._project_start

    def __call__(self) -> None:
        self.project()
        self.engine.state.start.connected[self.side] = False
