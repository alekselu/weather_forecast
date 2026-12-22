def deployStage(String phase, boolean saveEndpoints = false) {
    withEnv(["DEPLOY_PHASE=${phase}"]) {
        sh label: "deploy.sh stage ${phase}", script: '''#!/usr/bin/env bash
set -euo pipefail
export WEATHER_TF_STATE_DIR="${WEATHER_TF_STATE_DIR:-$HOME/.local/state/weather-forecast/terraform}"
export WEATHER_PREBUILT_DIR="${WEATHER_PREBUILT_DIR:-$HOME/.local/share/weather-forecast/prebuilt}"
bash deploy.sh stage "$DEPLOY_PHASE"
'''
    }
    if (saveEndpoints) {
        sh label: 'Save deployment endpoints', script: '''#!/usr/bin/env bash
set -euo pipefail
export WEATHER_TF_STATE_DIR="${WEATHER_TF_STATE_DIR:-$HOME/.local/state/weather-forecast/terraform}"
mkdir -p .deploy/jenkins-results
bash deploy.sh stage endpoints | tee ".deploy/jenkins-results/${BUILD_NUMBER}.txt"
'''
    }
}

pipeline {
    agent { label 'weather-openstack' }

    options {
        disableConcurrentBuilds()
        timestamps()
        timeout(time: 4, unit: 'HOURS')
        buildDiscarder(logRotator(numToKeepStr: '20'))
    }

    parameters {
        string(name: 'NAME_PREFIX', defaultValue: 'weather-jenkins', description: 'OpenStack resource prefix. Reuse for subsequent deployments.')
        string(name: 'WORKERS', defaultValue: '1', description: 'Number of worker VMs (increase only for an existing cluster).')
        string(name: 'CONTROL_FLAVOR', defaultValue: 'm1.medium', description: 'OpenStack control-plane flavor.')
        string(name: 'WORKER_FLAVOR', defaultValue: 'm1.small', description: 'OpenStack worker flavor.')
        string(name: 'SSH_JUMP_HOST', defaultValue: '', description: 'Optional SSH jump host, when internal IPs are not directly reachable.')
        booleanParam(name: 'PREFLIGHT_ONLY', defaultValue: false, description: 'Check the environment and quotas without provisioning VMs.')
        booleanParam(name: 'USE_PREBUILT_IMAGES', defaultValue: false, description: 'Use existing image archives instead of rebuilding them with Docker.')
    }

    environment {
        CLOUD_PROJECT_ENV = credentials('weather-openstack-env')
        SSH_KEY_PATH = credentials('weather-openstack-ssh-key')
        TF_IN_AUTOMATION = '1'
        ANSIBLE_FORCE_COLOR = 'false'
    }

    stages {
        stage('Preflight') {
            steps {
                script {
                    if (!(params.NAME_PREFIX ==~ /[a-z][a-z0-9-]*/) ||
                        !(params.WORKERS ==~ /[1-9][0-9]*/)) {
                        error('Use a lowercase resource prefix and a positive worker count.')
                    }
                    currentBuild.description = "${params.NAME_PREFIX}, ${params.WORKERS} worker(s)"
                }
                sh label: 'Ensure deployment tools are installed', script: 'bash deploy.sh setup'
                script { deployStage('preflight') }
            }
        }

        stage('Build and airgap artifacts') {
            when { expression { !params.PREFLIGHT_ONLY } }
            steps {
                script { deployStage('artifacts') }
            }
        }

        stage('Terraform infrastructure') {
            when { expression { !params.PREFLIGHT_ONLY } }
            steps {
                script { deployStage('infrastructure') }
            }
        }

        stage('Ansible Kubernetes cluster') {
            when { expression { !params.PREFLIGHT_ONLY } }
            steps {
                script { deployStage('cluster') }
            }
        }

        stage('Application, migrations and training') {
            when { expression { !params.PREFLIGHT_ONLY } }
            steps {
                script { deployStage('application') }
            }
        }

        stage('Verify forecast and readiness') {
            when { expression { !params.PREFLIGHT_ONLY } }
            steps {
                script { deployStage('verify', true) }
                archiveArtifacts artifacts: ".deploy/jenkins-results/${env.BUILD_NUMBER}.txt", fingerprint: false
            }
        }
    }

    post {
        success {
            script {
                if (params.PREFLIGHT_ONLY) {
                    echo 'Preflight completed successfully.'
                } else {
                    echo 'Deployment completed successfully. Endpoints are available in the last stage and build artifacts.'
                }
            }
        }
        failure {
            echo 'Deployment failed. See the failed stage and Console Output. Terraform state is retained for retry.'
        }
        aborted {
            echo 'Deployment interrupted. Terraform state is retained for retry.'
        }
    }
}
