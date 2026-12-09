# Adds the Lock Screen / Home Screen widget extension (app/widget) to the generated Xcode project
# and embeds it in the app (run in CI after `npx cap add ios`, from app/).
# Bundle ID com.wishootinghours.app.widget; iOS 17+ (older iPhones just don't offer the widget).
require 'fileutils'
require 'xcodeproj'

NAME = 'WIHoursWidget'
FileUtils.mkdir_p("ios/App/#{NAME}")
%w[WIHoursWidget.swift HuntViews.swift HuntAttributes.swift LiveHunt.swift Info.plist hours.json PrivacyInfo.xcprivacy].each { |f| FileUtils.cp("widget/#{f}", "ios/App/#{NAME}/#{f}") }

project = Xcodeproj::Project.open('ios/App/App.xcodeproj')
abort "#{NAME} already added" if project.targets.any? { |t| t.name == NAME }
app = project.targets.find { |t| t.name == 'App' }

widget = project.new_target(:app_extension, NAME, :ios, '17.0', nil, :swift)
group = project.main_group.new_group(NAME, NAME)
shared = group.new_file('HuntAttributes.swift')  # Live Activity data: compiled into both targets
widget.add_file_references([group.new_file('WIHoursWidget.swift'), group.new_file('HuntViews.swift'), shared])
widget.add_resources([group.new_file('hours.json'), group.new_file('PrivacyInfo.xcprivacy')])  # privacy manifest: nothing collected
group.new_file('Info.plist')
# App side: the LiveHunt plugin and MainViewController (ios_patch.py makes it the SceneDelegate window's root).
app.add_file_references([group.new_file('LiveHunt.swift'), shared])

# App privacy manifest (app/privacy/PrivacyInfo.xcprivacy): no tracking, nothing collected, UserDefaults for its own data.
# If the Capacitor template ever ships one, overwrite it rather than adding a second (duplicate bundle resource).
FileUtils.cp('privacy/PrivacyInfo.xcprivacy', 'ios/App/App/PrivacyInfo.xcprivacy')
unless app.resources_build_phase.files_references.any? { |r| r && r.path.to_s.end_with?('PrivacyInfo.xcprivacy') }
  app_group = project.main_group.find_subpath('App', false) or abort 'App group not found'
  app.add_resources([app_group.new_file('PrivacyInfo.xcprivacy')])
end

widget.build_configurations.each do |c|
  c.build_settings.merge!(
    'PRODUCT_NAME' => NAME,
    'PRODUCT_BUNDLE_IDENTIFIER' => 'com.wishootinghours.app.widget',
    'INFOPLIST_FILE' => "#{NAME}/Info.plist",
    'GENERATE_INFOPLIST_FILE' => 'NO',
    'IPHONEOS_DEPLOYMENT_TARGET' => '17.0',
    'TARGETED_DEVICE_FAMILY' => '1',
    'SWIFT_VERSION' => '5.0',
    'SWIFT_STRICT_CONCURRENCY' => 'complete',  # Swift 6 prep: data-race diagnostics as warnings
    'SKIP_INSTALL' => 'YES',
    'APPLICATION_EXTENSION_API_ONLY' => 'YES',
    'CODE_SIGN_STYLE' => 'Automatic',
    'LD_RUNPATH_SEARCH_PATHS' => ['$(inherited)', '@executable_path/Frameworks', '@executable_path/../../Frameworks'],
    # Overridden from the workflow's command line, like the app's; they must match the app's.
    'MARKETING_VERSION' => '1.0',
    'CURRENT_PROJECT_VERSION' => '1'
  )
end

# The app still supports iOS 15, which has no ActivityKit: link it weakly so the app launches there.
app.build_configurations.each do |c|
  flags = Array(c.build_settings['OTHER_LDFLAGS'] || '$(inherited)')
  c.build_settings['OTHER_LDFLAGS'] = flags + ['-weak_framework', 'ActivityKit']
  c.build_settings['SWIFT_STRICT_CONCURRENCY'] = 'complete'  # Swift 6 prep (warnings only in Swift 5 mode)
end

app.add_dependency(widget)
embed = app.copy_files_build_phases.find { |p| p.name == 'Embed Foundation Extensions' } ||
        app.new_copy_files_build_phase('Embed Foundation Extensions')
embed.symbol_dst_subfolder_spec = :plug_ins
embed.add_file_reference(widget.product_reference, true).settings = { 'ATTRIBUTES' => ['RemoveHeadersOnCopy'] }

project.save
puts "added #{NAME}"
