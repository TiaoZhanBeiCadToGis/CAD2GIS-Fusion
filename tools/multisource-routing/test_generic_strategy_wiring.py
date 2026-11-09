import ast
from pathlib import Path


def test_new_projects_default_to_spt_and_keep_previously_effective_strategies():
    # Inspect the actual child request strategy declaration, not module availability.
    tree=ast.parse(Path(__file__).with_name('generic_project_job.py').read_text('utf8'))
    guides=next(ast.literal_eval(node.value)for node in ast.walk(tree)if isinstance(node,ast.Assign)
        and any(isinstance(target,ast.Name)and target.id=='guides'for target in node.targets))
    assert set(guides['COST'])>={'SPT','MST_NEAR','COST_SHARE','LENGTH_SHARE'}
    assert set(guides['LENGTH'])>={'SPT','MST_NEAR','LENGTH_SHARE'}
