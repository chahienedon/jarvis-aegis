# aegis:path-bootstrap — resolve tools.*/core.* imports when run standalone
import os as _aegis_os, sys as _aegis_sys
_aegis_sys.path.insert(0, _aegis_os.path.dirname(_aegis_os.path.dirname(_aegis_os.path.abspath(__file__))))
# ---
from tools.ecc_tdd_workflow import run

def execute_tdd_workflow():
    """
    Execute the TDD (Test-Driven Development) workflow skill.
    
    This function will run the TDD workflow skill as defined in the ECC system.
    It will print the result of the execution to stdout.
    """
    try:
        result = run()
        print("TDD Workflow Execution Result:")
        print(result)
    except Exception as e:
        print(f"Error executing TDD workflow: {e}")

if __name__ == "__main__":
    execute_tdd_workflow()