import aws_cdk as core
import aws_cdk.assertions as assertions

from backend_infra.backend_infra_stack import BackendInfraStack


def test_stack_creates_three_scheduled_sync_lambdas():
    app = core.App()
    stack = BackendInfraStack(app, "backend-infra")
    template = assertions.Template.from_stack(stack)

    template.resource_count_is("AWS::Lambda::Function", 4)
    template.has_resource_properties("AWS::Lambda::Function", {
        "Handler": "cron_handler.handler",
        "FunctionName": "mf-cron-sync-primary-v3",
    })
    template.has_resource_properties("AWS::Lambda::Function", {
        "Handler": "cron_handler_secondary.handler",
        "FunctionName": "mf-cron-sync-secondary-v3",
    })
    template.has_resource_properties("AWS::Lambda::Function", {
        "Handler": "cron_handler_tertiary.handler",
        "FunctionName": "mf-cron-sync-tertiary-v3",
    })


def test_schedule_rules_run_sync_lambdas_one_after_another():
    app = core.App()
    stack = BackendInfraStack(app, "backend-infra")
    template = assertions.Template.from_stack(stack)

    template.has_resource_properties("AWS::Events::Rule", {
        "ScheduleExpression": "cron(30 18 * * ? *)",
        "Targets": assertions.Match.array_with([
            assertions.Match.object_like({"Arn": {"Fn::GetAtt": assertions.Match.array_with(["MFCronSyncHandler"])}}),
        ]),
    })
    template.has_resource_properties("AWS::Events::Rule", {
        "ScheduleExpression": "cron(45 18 * * ? *)",
        "Targets": assertions.Match.array_with([
            assertions.Match.object_like({"Arn": {"Fn::GetAtt": assertions.Match.array_with(["MFCronSyncHandlerSecondary"])}}),
        ]),
    })
    template.has_resource_properties("AWS::Events::Rule", {
        "ScheduleExpression": "cron(0 19 * * ? *)",
        "Targets": assertions.Match.array_with([
            assertions.Match.object_like({"Arn": {"Fn::GetAtt": assertions.Match.array_with(["MFCronSyncHandlerTertiary"])}}),
        ]),
    })
