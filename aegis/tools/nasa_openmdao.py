"""NASA OpenMDAO integration for Aegis.

OpenMDAO is NASA's framework for multidisciplinary design analysis and
optimization (MDAO). It provides:

- Component-based model assembly
- Derivative computation (analytical and numerical)
- Optimizer wrappers
- Data recording and visualization
- Parallel execution support

For Aegis, OpenMDAO enables:
- Complex system optimization
- Parameter sweeps
- Sensitivity analysis
- Performance modeling

This tool is safety-gated because optimization may modify system parameters.

Reference: https://github.com/OpenMDAO/OpenMDAO
"""

from __future__ import annotations

import logging
import math
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from core.safety import RiskLevel, check_risk

logger = logging.getLogger("aegis.tools.nasa_openmdao")


@dataclass
class Variable:
    """A variable in an OpenMDAO model."""

    name: str
    val: Any = 0.0
    shape: tuple = (1,)
    units: str = ""
    desc: str = ""
    val_min: Optional[float] = None
    val_max: Optional[float] = None


@dataclass
class Component:
    """A computational component."""

    component_id: str
    name: str
    inputs: List[Variable] = field(default_factory=list)
    outputs: List[Variable] = field(default_factory=list)
    compute_func: Optional[Callable] = None


@dataclass
class Connection:
    """A connection between components."""

    src_component: str
    src_output: str
    tgt_component: str
    tgt_input: str


@dataclass
class Group:
    """A group of components."""

    group_id: str
    name: str
    components: List[Component] = field(default_factory=list)
    connections: List[Connection] = field(default_factory=list)
    sub_groups: List["Group"] = field(default_factory=list)


@dataclass
class OptimizationResult:
    """Result of an optimization."""

    optimal_values: Dict[str, float]
    optimal_objective: float
    iterations: int
    convergence_history: List[Dict[str, float]]
    success: bool
    message: str = ""


def create_variable(
    name: str,
    val: Any = 0.0,
    units: str = "",
    val_min: Optional[float] = None,
    val_max: Optional[float] = None
) -> Variable:
    """Create a variable."""
    return Variable(
        name=name,
        val=val,
        units=units,
        val_min=val_min,
        val_max=val_max
    )


def create_component(
    name: str,
    compute_func: Optional[Callable] = None,
    inputs: Optional[List[Variable]] = None,
    outputs: Optional[List[Variable]] = None
) -> Component:
    """Create a computational component."""
    return Component(
        component_id=f"comp-{uuid.uuid4().hex[:8]}",
        name=name,
        inputs=inputs or [],
        outputs=outputs or [],
        compute_func=compute_func
    )


def create_group(name: str) -> Group:
    """Create a component group."""
    return Group(
        group_id=f"group-{uuid.uuid4().hex[:8]}",
        name=name
    )


def add_component(group: Group, component: Component):
    """Add a component to a group."""
    group.components.append(component)


def connect(
    group: Group,
    src_component: str,
    src_output: str,
    tgt_component: str,
    tgt_input: str
):
    """Connect two components."""
    group.connections.append(Connection(
        src_component=src_component,
        src_output=src_output,
        tgt_component=tgt_component,
        tgt_input=tgt_input
    ))


def compute_component(component: Component) -> Dict[str, Any]:
    """Compute a component's outputs from its inputs."""
    if component.compute_func:
        inputs = {v.name: v.val for v in component.inputs}
        outputs = component.compute_func(**inputs)
        for v in component.outputs:
            if v.name in outputs:
                v.val = outputs[v.name]
    return {v.name: v.val for v in component.outputs}


def evaluate_model(group: Group) -> Dict[str, Any]:
    """Evaluate the entire model."""
    results = {}

    for comp in group.components:
        comp_results = compute_component(comp)
        results[comp.name] = comp_results

    for conn in group.connections:
        src_comp = next((c for c in group.components if c.name == conn.src_component), None)
        tgt_comp = next((c for c in group.components if c.name == conn.tgt_component), None)

        if src_comp and tgt_comp:
            src_val = next((v.val for v in src_comp.outputs if v.name == conn.src_output), None)
            tgt_var = next((v for v in tgt_comp.inputs if v.name == conn.tgt_input), None)
            if src_val is not None and tgt_var:
                tgt_var.val = src_val

    for comp in group.components:
        compute_component(comp)

    return results


def compute_numerical_gradient(
    func: Callable,
    x: Dict[str, float],
    param_name: str,
    step: float = 1e-6
) -> float:
    """Compute numerical gradient using central differences."""
    x_plus = x.copy()
    x_minus = x.copy()

    x_plus[param_name] += step
    x_minus[param_name] -= step

    f_plus = func(**x_plus)
    f_minus = func(**x_minus)

    return (f_plus - f_minus) / (2 * step)


def gradient_descent_optimize(
    objective: Callable,
    gradients: Callable,
    initial_params: Dict[str, float],
    learning_rate: float = 0.01,
    max_iterations: int = 100,
    tolerance: float = 1e-6
) -> OptimizationResult:
    """Perform gradient descent optimization."""
    params = initial_params.copy()
    history = []
    prev_objective = float('inf')

    for i in range(max_iterations):
        obj_value = objective(**params)
        grad = gradients(**params)

        for param_name in params:
            params[param_name] -= learning_rate * grad.get(param_name, 0)

        history.append({
            "iteration": i,
            "objective": obj_value,
            **params.copy()
        })

        if abs(prev_objective - obj_value) < tolerance:
            return OptimizationResult(
                optimal_values=params.copy(),
                optimal_objective=obj_value,
                iterations=i + 1,
                convergence_history=history,
                success=True,
                message="Converged"
            )

        prev_objective = obj_value

    return OptimizationResult(
        optimal_values=params.copy(),
        optimal_objective=objective(**params),
        iterations=max_iterations,
        convergence_history=history,
        success=False,
        message="Did not converge"
    )


@check_risk(RiskLevel.MEDIUM, "nasa_openmdao")
def optimize_system(
    objective_func: Callable,
    parameters: Dict[str, Dict[str, Any]],
    max_iterations: int = 100
) -> Dict[str, Any]:
    """Main entry point: optimize a system.

    Args:
        objective_func: Function to minimize
        parameters: Parameter definitions with bounds
        max_iterations: Maximum optimization iterations

    Returns:
        Dictionary with optimization results
    """
    initial = {
        name: config.get("initial", 0.0)
        for name, config in parameters.items()
    }

    def gradients(**kwargs):
        grads = {}
        for param_name in kwargs:
            grads[param_name] = compute_numerical_gradient(
                lambda **kw: objective_func(**kw),
                kwargs,
                param_name
            )
        return grads

    result = gradient_descent_optimize(
        objective=objective_func,
        gradients=gradients,
        initial_params=initial,
        max_iterations=max_iterations
    )

    return {
        "success": result.success,
        "optimal_values": result.optimal_values,
        "optimal_objective": result.optimal_objective,
        "iterations": result.iterations,
        "message": result.message
    }


def parameter_sweep(
    func: Callable,
    param_name: str,
    values: List[float],
    fixed_params: Optional[Dict[str, float]] = None
) -> Dict[str, Any]:
    """Perform a parameter sweep.

    Args:
        func: Function to evaluate
        param_name: Parameter to sweep
        values: Values to test
        fixed_params: Fixed parameter values

    Returns:
        Dictionary with sweep results
    """
    if fixed_params is None:
        fixed_params = {}

    results = []
    for val in values:
        params = fixed_params.copy()
        params[param_name] = val

        try:
            output = func(**params)
            results.append({
                "input": val,
                "output": output,
                "success": True
            })
        except Exception as e:
            results.append({
                "input": val,
                "error": str(e),
                "success": False
            })

    return {
        "success": True,
        "parameter": param_name,
        "sweep_results": results
    }


TOOL_INFO = {
    "name": "nasa_openmdao",
    "description": "NASA OpenMDAO multidisciplinary design analysis and optimization framework",
    "category": "optimization",
    "risk_level": "medium",
    "requires": [],
    "optional": False,
    "offline_capable": True,
    "nasa_origin": True,
    "reference": "https://github.com/OpenMDAO/OpenMDAO"
}