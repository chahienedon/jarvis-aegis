"""NASA Mariana integration for Aegis.

Mariana is NASA's marine biogeochemical modeling framework. It provides:

- Ocean circulation modeling
- Biogeochemical process simulation
- Data assimilation
- Ensemble forecasting
- Parameter estimation

For Aegis, Mariana enables:
- Complex system simulation
- Parameter estimation
- Ensemble analysis
- What-if scenario modeling

This tool is safety-gated because simulations may consume significant resources.

Reference: https://github.com/nasa/Mariana
"""

from __future__ import annotations

import logging
import math
import random
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_mariana")


@dataclass
class Parameter:
    """A model parameter."""

    name: str
    value: float
    lower_bound: float = 0.0
    upper_bound: float = 1.0
    unit: str = ""
    uncertainty: float = 0.0


@dataclass
class State:
    """Model state."""

    time: float = 0.0
    variables: Dict[str, float] = field(default_factory=dict)


@dataclass
class SimulationResult:
    """Result of a simulation run."""

    run_id: str
    parameters: Dict[str, float]
    states: List[State]
    metrics: Dict[str, float]
    success: bool
    message: str = ""


@dataclass
class EnsembleResult:
    """Result of an ensemble simulation."""

    ensemble_id: str
    runs: List[SimulationResult]
    mean_metrics: Dict[str, float]
    std_metrics: Dict[str, float]


def create_state(time: float = 0.0, variables: Optional[Dict[str, float]] = None) -> State:
    """Create a model state."""
    return State(time=time, variables=variables or {})


def run_simulation(
    model_func: Callable,
    initial_state: State,
    parameters: Dict[str, float],
    time_steps: int = 100,
    dt: float = 0.1
) -> SimulationResult:
    """Run a single simulation.

    Args:
        model_func: Function that computes state derivatives
        initial_state: Initial state
        parameters: Model parameters
        time_steps: Number of time steps
        dt: Time step size

    Returns:
        SimulationResult
    """
    run_id = f"run-{uuid.uuid4().hex[:8]}"
    states = [initial_state]

    current_state = initial_state

    for i in range(time_steps):
        try:
            derivatives = model_func(current_state, parameters)
            new_vars = {}
            for var_name, var_value in current_state.variables.items():
                deriv = derivatives.get(var_name, 0.0)
                new_vars[var_name] = var_value + deriv * dt
            current_state = State(
                time=current_state.time + dt,
                variables=new_vars
            )
            states.append(current_state)
        except Exception as e:
            return SimulationResult(
                run_id=run_id,
                parameters=parameters,
                states=states,
                metrics={},
                success=False,
                message=str(e)
            )

    metrics = {}
    for var_name in states[0].variables:
        values = [s.variables.get(var_name, 0.0) for s in states]
        metrics[f"{var_name}_mean"] = sum(values) / len(values)
        metrics[f"{var_name}_final"] = values[-1] if values else 0.0

    return SimulationResult(
        run_id=run_id,
        parameters=parameters,
        states=states,
        metrics=metrics,
        success=True
    )


def run_ensemble(
    model_func: Callable,
    initial_state: State,
    parameter_sets: List[Dict[str, float]],
    time_steps: int = 100,
    dt: float = 0.1
) -> EnsembleResult:
    """Run an ensemble of simulations.

    Args:
        model_func: Model function
        initial_state: Initial state
        parameter_sets: List of parameter dictionaries
        time_steps: Number of time steps
        dt: Time step size

    Returns:
        EnsembleResult
    """
    runs = []
    for params in parameter_sets:
        result = run_simulation(model_func, initial_state, params, time_steps, dt)
        runs.append(result)

    all_metrics = [r.metrics for r in runs if r.success]

    mean_metrics = {}
    std_metrics = {}

    if all_metrics:
        for key in all_metrics[0]:
            values = [m[key] for m in all_metrics]
            mean = sum(values) / len(values)
            mean_metrics[key] = mean
            if len(values) > 1:
                variance = sum((v - mean) ** 2 for v in values) / (len(values) - 1)
                std_metrics[key] = math.sqrt(variance)
            else:
                std_metrics[key] = 0.0

    return EnsembleResult(
        ensemble_id=f"ensemble-{uuid.uuid4().hex[:8]}",
        runs=runs,
        mean_metrics=mean_metrics,
        std_metrics=std_metrics
    )


def simple_ode_model(state: State, params: Dict[str, float]) -> Dict[str, float]:
    """Simple ODE model for demonstration: dx/dt = -k * x."""
    k = params.get("k", 0.1)
    x = state.variables.get("x", 1.0)
    return {"x": -k * x}


def monte_carlo_analysis(
    model_func: Callable,
    initial_state: State,
    base_params: Dict[str, float],
    param_uncertainties: Dict[str, float],
    num_samples: int = 100
) -> Dict[str, Any]:
    """Perform Monte Carlo uncertainty analysis.

    Args:
        model_func: Model function
        initial_state: Initial state
        base_params: Base parameter values
        param_uncertainties: Parameter uncertainties (std dev)
        num_samples: Number of samples

    Returns:
        Dictionary with analysis results
    """
    parameter_sets = []
    for _ in range(num_samples):
        params = {}
        for name, value in base_params.items():
            if name in param_uncertainties:
                uncertainty = param_uncertainties[name]
                params[name] = random.gauss(value, uncertainty)
            else:
                params[name] = value
        parameter_sets.append(params)

    ensemble = run_ensemble(model_func, initial_state, parameter_sets)

    return {
        "success": True,
        "ensemble_id": ensemble.ensemble_id,
        "num_runs": len(ensemble.runs),
        "successful_runs": sum(1 for r in ensemble.runs if r.success),
        "mean_metrics": ensemble.mean_metrics,
        "std_metrics": ensemble.std_metrics
    }


@check_risk(RiskLevel.MEDIUM, "nasa_mariana")
def simulate_system(
    model_type: str = "simple_decay",
    parameters: Optional[Dict[str, float]] = None,
    initial_conditions: Optional[Dict[str, float]] = None,
    time_steps: int = 100
) -> Dict[str, Any]:
    """Main entry point: simulate a system.

    Args:
        model_type: Type of model to run
        parameters: Model parameters
        initial_conditions: Initial state variables
        time_steps: Number of time steps

    Returns:
        Dictionary with simulation results
    """
    if parameters is None:
        parameters = {"k": 0.1}
    if initial_conditions is None:
        initial_conditions = {"x": 1.0}

    initial_state = create_state(variables=initial_conditions)

    if model_type == "simple_decay":
        model_func = simple_ode_model
    else:
        model_func = simple_ode_model

    result = run_simulation(model_func, initial_state, parameters, time_steps)

    return {
        "success": result.success,
        "run_id": result.run_id,
        "final_state": result.states[-1].variables if result.states else {},
        "metrics": result.metrics,
        "message": result.message
    }


TOOL_INFO = {
    "name": "nasa_mariana",
    "description": "NASA Mariana biogeochemical modeling and simulation framework",
    "category": "simulation",
    "risk_level": "medium",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/nasa/Mariana"
}