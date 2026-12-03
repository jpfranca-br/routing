"""Interface do otimizador. Implementações: GoogleRouteOptimizer (e, no futuro, VROOM)."""

from abc import ABC, abstractmethod

from app.models import Problem, Solution


class OptimizerError(RuntimeError):
    pass


class Optimizer(ABC):
    @abstractmethod
    def optimize(self, problem: Problem) -> Solution:
        """Resolve o problema. Deve marcar reservas usadas e paradas inviáveis."""
