from rest_framework import serializers
from . import models as m

def serializer(model, fields='__all__'):
    return type(model.__name__+'Serializer',(serializers.ModelSerializer,),{'Meta':type('Meta',(),{'model':model,'fields':fields})})

ProjectSerializer=serializer(m.Project,['id','name','key','created_at'])
ComponentSerializer=serializer(m.Component)
VersionBase=serializer(m.CaseVersion)
class VersionSerializer(VersionBase):
    def to_representation(self,obj):
        result=super().to_representation(obj)
        result['original_components']=[str(x.id) for x in obj.components.all()]
        if not hasattr(self,'_automation_information'):
            from .automation_information import information_for_versions
            instances=self.parent.instance if isinstance(self.parent,serializers.ListSerializer) else [obj]
            self._automation_information=information_for_versions(instances)
        result.update(self._automation_information.get(obj.id,{}))
        return result
    template_snapshot=serializers.SerializerMethodField()
    def get_template_snapshot(self,obj):
        from .case_templates import effective_template
        return effective_template(obj)
    key=serializers.CharField(source='case.key',read_only=True)
    components=serializers.SerializerMethodField()
    def get_components(self,obj):
        from .component_consolidation import canonical_component_map
        if not hasattr(self,'_component_aliases'):self._component_aliases={}
        project=obj.case.project_id
        if project not in self._component_aliases:self._component_aliases[project]=canonical_component_map(project)
        aliases=self._component_aliases[project]
        return list(dict.fromkeys(aliases.get(str(x.id),str(x.id)) for x in obj.components.all()))

class RunSerializer(serializer(m.Run)):
    imports=serializers.SerializerMethodField()
    def get_imports(self,obj):
        return [{'id':str(job.id),'state':job.state,'error':job.error,'has_source':bool(job.source),
                 'has_full':bool(job.full_archive),'checksum':job.checksum,'ci':job.metadata}
                for job in obj.importjob_set.all()]
class ExecutionSerializer(serializer(m.Execution)):
    reset_generation=serializers.SerializerMethodField()
    def get_reset_generation(self,obj):
        return obj.run.metadata.get('reset_generation',0)
    mixed_versions=serializers.SerializerMethodField()
    def get_mixed_versions(self,obj):
        versions={r.get('environment_revision') for r in obj.results.values() if r.get('status')!='NOT_RUN'}
        return len(versions)>1
AttachmentSerializer=serializer(m.Attachment,['id','project','version','execution','step_id','name','sha256','size','author','created_at'])
CredentialSerializer=serializer(m.Credential,['id','owner','name','base_url','state','checked_at','created_at'])
class ImportSerializer(serializer(m.ImportJob,['id','project','connection','author','remote_job','state','error','checksum','run','attempts','updated_at','created_at','metadata','has_source','has_full'])):
    has_source=serializers.SerializerMethodField()
    has_full=serializers.SerializerMethodField()
    def get_has_source(self,obj):return bool(obj.source)
    def get_has_full(self,obj):return bool(obj.full_archive)
